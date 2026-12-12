# Copyright (C) 2026 PokerPilot contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Natural-language → JQL translation via a one-shot LLM call.

Deliberately NOT an agent: no ReAct loop, no tools, no state — a single
prompt-in/JQL-out translation, same pattern as voice.py's transcriber.
Reuses the shared ChatOllama client from agent.graph.
"""
from __future__ import annotations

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


def to_jql(
    text: str,
    statuses: list[str] | None = None,
    validate=None,
) -> str:
    """Translate a natural-language request into JQL. Raises RuntimeError
    if the LLM is unreachable or the request isn't translatable.
    `statuses` are the project's real status names — feeding them to the
    model stops it inventing 'Todo' instead of 'To Do'.
    `validate` (jql -> error-or-None) adds one bounded self-correction:
    if Jira rejects the first attempt, the model sees its own broken
    JQL plus the error and fixes it — silent 400s become self-heals."""
    jql = _translate(text, statuses)
    if validate is not None and (err := validate(jql)):
        fixed = _translate(
            f"{text.strip()}\n\nYour previous JQL `{jql}` was rejected: "
            f"{err}\nReturn ONLY the corrected JQL.",
            statuses,
        )
        # keep the repair even if it also fails — its error surfaces
        # honestly; the alternative is showing the same broken query
        return fixed
    return jql


def _translate(text: str, statuses: list[str] | None = None) -> str:
    """One LLM shot: NL -> JQL, then deterministic enforcement."""
    llm = _get_llm()
    if llm is None:
        raise RuntimeError(
            "Ollama is unreachable — cannot translate the query."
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
    # the model drops quotes around multi-word names ("To Do") and
    # invents spellings ("Todo") — snap values to the real list
    if statuses:
        jql = _normalize_statuses(jql, statuses)
    return jql
