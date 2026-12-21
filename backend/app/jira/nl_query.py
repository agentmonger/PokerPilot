# Copyright (C) 2026 PokerPilot contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Natural-language → JQL translation via a one-shot LLM call.

Deliberately NOT an agent: no ReAct loop, no tools, no state — a single
prompt-in/JQL-out translation, same pattern as voice.py's transcriber.
Reuses the shared chat-model client from agent.graph.

Successful translations are cached by normalized text + a context
fingerprint (project + status names): repeated asks cost zero model
turns, and a config change invalidates itself instead of serving
stale JQL. Deliberately exact-normalized matching only — "open" and
"closed" tickets are ~90% similar strings with opposite meaning, so
fuzzy matching is off the table.
"""
from __future__ import annotations

import hashlib
import os
import re

from app.agent.graph import _get_llm

_PROMPT = """\
Convert the user's ticket-search request into a Jira JQL query.

Available fields: summary, description, status, issuetype
(Story / Task / Bug / Sub-task), assignee, reporter, labels, sprint,
"Story point estimate", created, updated.
Useful functions: currentUser(), openSprints(), futureSprints(),
IS EMPTY / IS NOT EMPTY.
{status_rule}
Rules:
- Reply with ONLY the JQL — no explanation, no markdown, no code fences.
- Never emit placeholder values like "name", "project name" or
  "someone" — if the request gives no concrete value, omit the clause.
- A person's name means assignee or reporter: assignee = "name".
- "unestimated" -> "Story point estimate" IS EMPTY.
- {scope_rule}
- Prefer ORDER BY created DESC when no ordering is implied.
- If the request cannot be a ticket query, reply: INVALID

Request: {text}"""

_FENCE = re.compile(r"^```\w*\s*|\s*```$")
_ORDER_BY = re.compile(r"\s+ORDER\s+BY\s+.*$", re.I)
_PROJECT_CLAUSE = re.compile(r'\bproject\s*=\s*"?([A-Za-z0-9_-]+)"?', re.I)
_STATUS_IN = re.compile(r"\bstatus\s+in\s*\(([^)]*)\)", re.I)
_STATUS_EQ = re.compile(
    r"\bstatus\s*=\s*(\"[^\"]*\"|'[^']*'|[^()\"']+?)"
    r"\s*(?=\s+AND\s|\s+OR\s|\s+ORDER\s+BY|$|\))",
    re.I,
)


def _canon_status(value: str, statuses: list[str]) -> str:
    """Map a raw status value to the project's real name (space/case
    insensitive: 'todo' -> 'To Do'), always returned double-quoted —
    Jira rejects unquoted multi-word names."""
    v = value.strip().strip("\"'")
    for s in statuses:
        if re.sub(r"\s+", "", s).lower() == re.sub(r"\s+", "", v).lower():
            return f'"{s}"'
    return f'"{v}"' if v else '""'


def _normalize_statuses(jql: str, statuses: list[str]) -> str:
    """Rewrite status clauses so every value is a quoted real name."""
    jql = _STATUS_IN.sub(
        lambda m: "status IN ("
        + ", ".join(
            _canon_status(v, statuses) for v in m.group(1).split(",") if v.strip()
        )
        + ")",
        jql,
    )
    return _STATUS_EQ.sub(
        lambda m: f"status = {_canon_status(m.group(1), statuses)}", jql
    )


def _project_key() -> str | None:
    """Default project, derived from the configured JIRA_JQL."""
    m = re.search(r"project\s*=\s*\"?(\w+)\"?", os.getenv("JIRA_JQL", ""), re.I)
    return m.group(1) if m else None


_CACHE: dict[str, str] = {}
_CACHE_MAX = 500


def _cache_key(text: str, statuses: list[str] | None) -> str:
    """Normalized request + a fingerprint of everything that shapes the
    answer — new statuses or a new configured project must not see
    yesterday's JQL."""
    norm = re.sub(r"\s+", " ", text.strip().lower())
    ctx = hashlib.sha1(
        (
            (_project_key() or "")
            + "|"
            + "|".join(sorted(statuses or []))
        ).encode()
    ).hexdigest()[:12]
    return f"{ctx}:{norm}"


def to_jql(
    text: str,
    statuses: list[str] | None = None,
    validate=None,
) -> str:
    """Translate a natural-language request into JQL. Raises RuntimeError
    if the LLM is unreachable or the request isn't translatable.
    Successful answers are remembered — an identical ask costs no model
    turn the second time."""
    key = _cache_key(text, statuses)
    if key in _CACHE:
        _CACHE[key] = _CACHE.pop(key)
        return _CACHE[key]
    jql = _to_jql_fresh(text, statuses, validate)
    if len(_CACHE) >= _CACHE_MAX:
        _CACHE.pop(next(iter(_CACHE)))
    _CACHE[key] = jql
    return jql


def _to_jql_fresh(
    text: str,
    statuses: list[str] | None = None,
    validate=None,
) -> str:
    """The uncached path: LLM translate + self-correction layers.
    `statuses` are the project's real status names — feeding them to the
    model stops it inventing 'Todo' instead of 'To Do'.
    `validate` (jql -> error-or-None) adds one bounded self-correction:
    if Jira rejects the first attempt or the board comes back empty,
    the model sees its own broken JQL plus the reason and fixes it —
    silent 400s and hallucinated clauses become self-heals. An
    UNMUTATED answer that matches nothing is kept as-is: nothing was
    mangled, so a second guess would just be second-guessing."""
    try:
        jql, mutated = _translate_one(text, statuses)
    except RuntimeError as first:
        # small models declare INVALID on a misspelling rather than
        # guessing — one retry that decouples spell-fixing from the
        # JQL decision before the error reaches the SM
        try:
            # the leniency answer's own mutation flag drives the
            # empty check — the first attempt never produced one
            jql, mutated = _translate_one(
                f"{text.strip()}\n\n(Fix any spelling mistakes first, "
                "then translate. Reply INVALID only if the request has "
                "nothing to do with Jira tickets.)",
                statuses,
            )
        except RuntimeError:
            # surface the SM's own words in the error, not the
            # augmented retry prompt
            raise first from None
    if validate is not None and (err := validate(jql)):
        if err == "matched no tickets" and not mutated:
            return jql  # faithful query, honest empty board
        fixed, _ = _translate_one(
            f"{text.strip()}\n\nYour previous JQL `{jql}` was rejected: "
            f"{err}\nReturn ONLY the corrected JQL — but if it already "
            "captures the request faithfully, return it unchanged.",
            statuses,
        )
        # keep the repair even if it also fails — its error surfaces
        # honestly; the alternative is showing the same broken query
        return fixed
    return jql


def _tidy(jql: str) -> str:
    """After a clause is cut mid-chain, collapse the connectors and
    empty groups it left behind — loop until stable for nested holes."""
    prev = None
    while prev != jql:
        prev = jql
        jql = re.sub(r"\(\s*(?:AND|OR)\s+", "(", jql, flags=re.I)
        jql = re.sub(r"\s+(?:AND|OR)\s*\)", ")", jql, flags=re.I)
        jql = re.sub(r"\(\s*\)", "", jql)
        jql = re.sub(r"\b(?:AND|OR)\s+(?:AND|OR)\b", "AND", jql, flags=re.I)
        jql = re.sub(r"\s+(?:AND|OR)\s*$", "", jql, flags=re.I)
        jql = re.sub(r"^\s*(?:AND|OR)\s+", "", jql).strip()
    return jql


def _translate(text: str, statuses: list[str] | None = None) -> str:
    """One LLM shot: NL -> JQL, then deterministic enforcement."""
    return _translate_one(text, statuses)[0]


def _translate_one(
    text: str, statuses: list[str] | None = None
) -> tuple[str, bool]:
    """The translate plus whether enforcement changed the model's
    answer — callers use `mutated` to decide if an empty board smells
    like a hallucinated clause (retry) or an honest zero (keep)."""
    llm = _get_llm()
    if llm is None:
        raise RuntimeError(
            "The LLM is unreachable — cannot translate the query."
        )
    project = _project_key()
    scope_rule = (
        f"Unless the request names a different project, always scope "
        f"to project = {project}."
        if project
        else "Only restrict to a project when the request names one."
    )
    status_rule = (
        "Valid status names in this project: "
        + ", ".join(statuses)
        + " — use these EXACT names for status filters."
        if statuses
        else ""
    )
    resp = llm.invoke(
        _PROMPT.format(
            scope_rule=scope_rule, status_rule=status_rule, text=text.strip()
        )
    )
    jql = resp.content if isinstance(resp.content, str) else str(resp.content)
    jql = _FENCE.sub("", jql.strip()).strip()
    if not jql or jql.upper() == "INVALID":
        raise RuntimeError(f"Can't translate that into a ticket query: {text}")
    raw = jql  # enforcement below may rewrite/strip — callers compare
    # an 8B can ignore the scope rule — or hallucinate a project key
    # ("SCRM" for "SCRUM"). Enforce the configured project either way.
    # ORDER BY must stay last, so the clause goes before it.
    if project:
        if _PROJECT_CLAUSE.search(jql):
            jql = _PROJECT_CLAUSE.sub(f"project = {project}", jql, count=1)
        else:
            m = _ORDER_BY.search(jql)
            body, tail = (
                (jql[: m.start()], jql[m.start() :]) if m else (jql, "")
            )
            jql = f"project = {project} AND ({body}){tail}"
    elif m := _PROJECT_CLAUSE.search(jql):
        # no configured scope — an invented project clause is only
        # believable if it looks like a real Jira key (UPPERCASE);
        # placeholders like "project name" can only yield empty boards
        val = m.group(1).strip('"')
        if val != val.upper() or " " in val:
            # the clause regex stops at spaces — strip the WHOLE quoted
            # value so `"project name"` doesn't leave ` name"` behind
            jql = re.sub(
                r'\bproject\s*=\s*(?:"[^"]*"|\'[^\']*\'|[A-Za-z0-9_-]+)',
                "",
                jql,
                count=1,
                flags=re.I,
            )
            jql = _tidy(jql)
    # same placeholder disease on person fields — assignee = "name"
    # matches nobody, and IS NOT EMPTY would add a constraint the
    # request never stated: drop the clause, tidy the hole it leaves.
    # Only tidy when something was actually cut — the collapse pass
    # is connector-blind inside quoted values
    stripped = re.sub(
        r'(?:assignee|reporter)\s*=\s*"(?:name|someone|person|user)"',
        "",
        jql,
        flags=re.I,
    )
    if stripped != jql:
        jql = _tidy(stripped)
    # the model drops quotes around multi-word names ("To Do") and
    # invents spellings ("Todo") — snap values to the real list
    if statuses:
        jql = _normalize_statuses(jql, statuses)
    return jql, jql != raw
