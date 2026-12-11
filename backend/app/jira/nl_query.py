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


def _project_key() -> str | None:
    """Default project, derived from the configured JIRA_JQL."""
    m = re.search(r"project\s*=\s*\"?(\w+)\"?", os.getenv("JIRA_JQL", ""), re.I)
    return m.group(1) if m else None


def to_jql(text: str, statuses: list[str] | None = None) -> str:
    """Translate a natural-language request into JQL. Raises RuntimeError
    if the LLM is unreachable or the request isn't translatable.
    `statuses` are the project's real status names — feeding them to the
    model stops it inventing 'Todo' instead of 'To Do'."""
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
    return jql
