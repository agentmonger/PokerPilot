# Copyright (C) 2026 PokerPilot contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""LangGraph facilitator agent — ReAct loop.

The LLM orchestrates: it calls tools (get_ticket / get_participants /
get_votes / get_discussion / add_note / whisper /
start_discussion / propose / commit_estimate) to fetch data and record
decisions. Python only provides tools, guards, and transport.

The LLM is a HARD dependency: if it is unreachable, agent_step raises
and the session does not proceed. Any LangChain chat model works —
LLM_PROVIDER picks ollama (default), openai (any OpenAI-compatible
endpoint), or anthropic.

Graph: agent <-> tools (ToolNode) until the model answers without a tool
call. Session events arrive as HumanMessages; the agent's final text is
read back from state["discussion"].
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
import uuid
from typing import Annotated, TypedDict

log = logging.getLogger(__name__)

from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode, tools_condition

from app.agent.prompts import SYSTEM_PROMPT
from app.agent.tools import TOOLS, _FIELD_ALIASES
from app.models import Ticket, TicketChange

# ---------------------------------------------------------------------------
# LLM access (lazy)
# ---------------------------------------------------------------------------

_llm = None
_last_probe = 0.0
# when the last probe failed, wait this long before trying again — a
# down LLM shouldn't be re-pinged on every single request
_PROBE_COOLDOWN = 5.0

_PROVIDER = os.getenv("LLM_PROVIDER", "ollama").lower()
# generic override — always wins; provider-scoped
# LLM_<PROVIDER>_BASE_URL supplies the per-provider default (compose
# points it at host.docker.internal, or the ollama service under the
# local-llm overlay); empty hands the adapter its own SDK default
# (api.openai.com/v1, api.anthropic.com, localhost:11434)
_BASE_URL = os.getenv("LLM_BASE_URL", "").rstrip("/")
_PROVIDER_BASE = os.getenv(f"LLM_{_PROVIDER.upper()}_BASE_URL",
                         "").rstrip("/")
_API_KEY = os.getenv("LLM_API_KEY") or None
# same layering as _base(): generic LLM_MODEL wins, then the
# provider-scoped LLM_<PROVIDER>_MODEL, then the built-in default —
# which only suits the default provider (the prompts are tuned on it)
_MODEL = (os.getenv("LLM_MODEL")
          or os.getenv(f"LLM_{_PROVIDER.upper()}_MODEL")
          or "llama3.1:8b")


def _base() -> str:
    return _BASE_URL or _PROVIDER_BASE


def _adapter(mod: str):
    """Lazy-import the provider's LangChain adapter — it's an optional
    install, so a missing one gets a fix-it message."""
    import importlib
    try:
        return importlib.import_module(mod)
    except ImportError:
        raise ImportError(
            f"LLM_PROVIDER={_PROVIDER!r} needs {mod} — "
            f"pip install {mod} or rebuild with "
            f"LLM_PROVIDER={_PROVIDER}") from None


def _chat_model():
    kw = {"model": _MODEL, "temperature": 0.3}
    if _base():
        kw["base_url"] = _base()
    if _PROVIDER == "ollama":
        return _adapter("langchain_ollama").ChatOllama(**kw)
    if _PROVIDER == "anthropic":
        return _adapter("langchain_anthropic").ChatAnthropic(
            api_key=_API_KEY, **kw)
    if _PROVIDER == "openai":
        return _adapter("langchain_openai").ChatOpenAI(
            api_key=_API_KEY, **kw)
    raise ValueError(
        f"unknown LLM_PROVIDER {_PROVIDER!r} "
        f"(ollama | openai | anthropic)")


def _get_llm():
    """Return the configured chat model, or None if unreachable.
    A failed probe latches only for _PROBE_COOLDOWN seconds — if the
    LLM comes up later, the app recovers without a restart."""
    global _llm, _last_probe
    if _llm is not None or time.time() - _last_probe < _PROBE_COOLDOWN:
        return _llm
    _last_probe = time.time()
    try:
        candidate = _chat_model()
        # cheap probe — raises if the LLM is down
        candidate.invoke("ping")
        _llm = candidate
    except Exception as e:
        log.warning("llm probe failed (%s @ %s): %s",
                    _PROVIDER, _base() or "provider default", e)
        _llm = None
    return _llm


# ---------------------------------------------------------------------------
# ReAct agent
# ---------------------------------------------------------------------------

def _append(a: list | None, b: list | None) -> list:
    """Channel reducer for lists a turn may write more than once —
    parallel add_note/whisper calls in one step would crash a plain
    LastValue channel with InvalidUpdateError."""
    return (a or []) + (b or [])


class AgentState(TypedDict, total=False):
    ticket: Ticket | None        # None in lobby/private scopes — no round open
    store: object                  # JiraClient — injected for commit_estimate
    votes: dict[str, int]          # voter -> points
    participants: list             # Participant objects in the room
    discussion_notes: Annotated[list[str], _append]  # add_note writes
    messages: Annotated[list, add_messages]
    discussion: str                # agent's latest spoken message
    proposed_points: int | None    # set by the propose tool
    proposed_comment: str | None   # comment draft the SM reviews pre-approve
    needs_discussion: bool         # set by the start_discussion tool
    committed_points: int | None   # set by the commit_estimate tool
    whispers: Annotated[list, _append]  # queued by whisper tool


# small models sometimes emit a tool call as raw text instead of a real
# tool_call — e.g. {"name": "propose", "parameters": {"points": 8}} or
# "[get_votes()]". Detect the pattern and convert it into a real call so
# the intent is honored through ToolNode (whose validation also teaches
# the model the correct schema on failure).
_TOOL_NAMES = {t.name for t in TOOLS}
_FAKE_JSON_CALL = re.compile(
    r'\{\s*"name"\s*:\s*"(\w+)"\s*,\s*"parameters"\s*:\s*(\{.*\})\s*\}',
    re.S,
)
# "[tool()]", "(toolname)", "[toolname]" — all convert to a real call
# when the name matches a real tool (prose like "(the facilitator)"
# never matches _TOOL_NAMES, so no false positives)
_FAKE_BRACKET_CALL = re.compile(r"[\(\[]\s*(\w+)(?:\(\))?\s*[\)\]]")
# small models also NARRATE decisions instead of calling the tool —
# "I propose an estimate of 8". Convert that prose into a real propose
# call or the round deadlocks (phase never reaches proposed, so the SM
# can never approve). Restricted to deck values to avoid guessing.
_PROSE_PROPOSE = re.compile(
    r"\bpropos\w*\b[^.\n]{0,80}?\b(1|2|3|5|8|13|21)\b", re.I
)


def _repair_tool_calls(resp):
    if getattr(resp, "tool_calls", None):
        return resp
    content = resp.content
    if not isinstance(content, str):
        return resp
    name, args = None, {}
    m = _FAKE_JSON_CALL.search(content)
    if m and m.group(1) in _TOOL_NAMES:
        name = m.group(1)
        try:
            args = json.loads(m.group(2))
        except json.JSONDecodeError:
            args = {}
        content = content[: m.start()] + content[m.end() :]
    else:
        m = _FAKE_BRACKET_CALL.search(content)
        if m and m.group(1) in _TOOL_NAMES:
            name = m.group(1)
            content = content[: m.start()] + content[m.end() :]
        else:
            m = _PROSE_PROPOSE.search(content)
            if m:
                name = "propose"
                args = {
                    "points": int(m.group(1)),
                    "rationale": content.strip(),
                }
    if name is None:
        return resp
    return resp.model_copy(
        update={
            "tool_calls": [
                {
                    "name": name,
                    "args": args,
                    "id": f"repaired_{uuid.uuid4().hex[:8]}",
                    "type": "tool_call",
                }
            ],
            "content": content.strip() or "…",
        }
    )


def _agent_node(state: AgentState) -> dict:
    llm = _get_llm()
    if llm is None:
        raise RuntimeError(
            "The LLM is unreachable — the facilitator agent cannot run."
        )
    resp = llm.bind_tools(TOOLS).invoke(
        [SystemMessage(SYSTEM_PROMPT)] + (state.get("messages") or [])
    )
    resp = _repair_tool_calls(resp)
    update: dict = {"messages": [resp]}
    if not getattr(resp, "tool_calls", None):
        content = resp.content
        update["discussion"] = (
            content if isinstance(content, str) else str(content)
        )
    return update


_builder = StateGraph(AgentState)
_builder.add_node("agent", _agent_node)
_builder.add_node("tools", ToolNode(TOOLS))
_builder.add_edge(START, "agent")
_builder.add_conditional_edges("agent", tools_condition)  # -> "tools" or END
_builder.add_edge("tools", "agent")

graph = _builder.compile()


def agent_step(state: AgentState) -> dict:
    """Run one agent turn for a session event. Raises if the LLM is
    unreachable — the application cannot run without it."""
    if _get_llm() is None:
        raise RuntimeError(
            "The LLM is unreachable — the facilitator agent cannot run."
        )
    return graph.invoke(state)


# ---------- discussion -> field-edit extraction ----------
#
# Instead of a per-message tool call + popup, the round's raw chat is
# collected and THIS one-shot pass runs at the review moment (Get
# proposal / approve): the LLM reads the whole discussion and returns
# the complete field set in one answer. Cheaper, and it sees the full
# context — so "add name, age, address" merges with "include all
# necessary fields" instead of competing with it.

_EXTRACT_SYSTEM = """You extract Jira ticket field edits from a planning
discussion. Read the discussion and decide which fields people asked to
change. Return ONLY JSON shaped:
{"field": {"value": "new content", "reason": "who asked and why"}}
Allowed fields: summary, description, labels (comma-separated text).
Merge every related request into ONE final value per field — additions
combine into a single coherent text, replacements override. A request
with no concrete content (e.g. "make it better") is not an edit.
If no field needs changing, return {}."""

_EXTRACT_JSON = re.compile(r"\{.*\}", re.S)


def _parse_extracted_changes(
    text: str, ticket_key: str
) -> list[TicketChange] | None:
    """Tolerant parser for the extractor's answer — small models wrap
    JSON in prose, so grab the first {...} block and validate shape.
    Returns None when the output can't be parsed at all (caller keeps
    the cursor so a retry can re-run); [] means a legit 'nothing to
    change' answer. Accepts both {"f": {"value":...}} and {"f": "..."}."""
    m = _EXTRACT_JSON.search(text or "")
    if not m:
        return None
    try:
        data = json.loads(m.group(0))
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    out: list[TicketChange] = []
    for raw_field, spec in data.items():
        field = _FIELD_ALIASES.get(str(raw_field).strip().lower())
        if field is None:
            continue
        # models simplify the schema — a bare string IS the value
        if isinstance(spec, str):
            value, reason = spec.strip(), ""
        elif isinstance(spec, dict):
            value = str(spec.get("value") or "").strip()
            reason = str(spec.get("reason") or "")
        else:
            continue
        if not value:
            continue
        out.append(
            TicketChange(
                id=uuid.uuid4().hex[:8],
                ticket_key=ticket_key,
                field=field,
                value=value,
                reason=reason,
            )
        )
    return out


def extract_ticket_changes(
    chat_log: list[str], ticket: Ticket
) -> list[TicketChange] | None:
    """One-shot extraction over the round's whole discussion.
    None = no usable answer (LLM down or unparseable) — the caller
    leaves the cursor unmoved so the review button can retry."""
    llm = _get_llm()
    if llm is None:
        return None
    resp = llm.invoke(
        [
            SystemMessage(_EXTRACT_SYSTEM),
            HumanMessage(
                f'Ticket {ticket.key}: "{ticket.summary}"\n'
                f"Current description: {ticket.description or '(empty)'}\n"
                f"Current labels: {', '.join(ticket.labels) or '(none)'}\n\n"
                "Discussion:\n" + "\n".join(chat_log[-200:])
            ),
        ]
    )
    raw = str(resp.content)
    parsed = _parse_extracted_changes(raw, ticket.key)
    if parsed is None:
        # diagnosable — the next 'no changes' report needs evidence
        log.warning(
            "[extract] unparseable output for %s: %s", ticket.key, raw[:400]
        )
    return parsed


_POLISH_SYSTEM = """You clean up Jira field text a Scrum Master approved.
For each field, fix grammar, spelling and structure (bullets or a
simple list when the text enumerates items) — preserve every fact and
detail verbatim, change NOTHING semantically. Return ONLY JSON shaped:
{"field": "cleaned text"}"""


def polish_field_updates(
    ticket_key: str, values: dict[str, str]
) -> dict[str, str]:
    """One-shot cleanup of the SM's reviewed field values — the final
    wording pass before anything lands in Jira. Falls back to the raw
    text on any parse trouble: the SM's words are never lost."""
    llm = _get_llm()
    if llm is None:
        return values
    resp = llm.invoke(
        [
            SystemMessage(_POLISH_SYSTEM),
            HumanMessage(
                f"Ticket {ticket_key} — reviewed field values:\n"
                + json.dumps(values, indent=1)
            ),
        ]
    )
    m = _EXTRACT_JSON.search(str(resp.content))
    if not m:
        return values
    try:
        data = json.loads(m.group(0))
    except json.JSONDecodeError:
        return values
    if not isinstance(data, dict):
        return values
    return {
        field: str(data.get(field) or "").strip() or value
        for field, value in values.items()
    }


def generate_session_farewell(facts: dict) -> str | None:
    """One-shot wrap-up line for the end-of-session screen, grounded
    in what the session actually did. Returns None when the model
    can't answer — the caller falls back to a fact-based line so the
    room closing never blocks on the LLM."""
    llm = _get_llm()
    if llm is None:
        return None
    prompt = (
        "You are the AI facilitator of a planning-poker session that "
        "just ended. Write ONE short wrap-up line (under 20 words) that "
        "reflects what actually happened — celebrate real outcomes, and "
        "if nothing was estimated, say so warmly and invite a next "
        "time. If sm_note is present, let it inspire the line — "
        "capture its spirit, never quote it back. No greeting, no "
        "quotes, no emoji — just the line."
    )
    try:
        resp = llm.invoke(
            [
                SystemMessage(content=prompt),
                HumanMessage(content=json.dumps(facts)),
            ]
        )
    except Exception as e:
        log.warning("session farewell generation failed: %s", e)
        return None
    text = (getattr(resp, "content", "") or "").strip().strip('"')
    return text[:200] or None
