"""LangGraph Scrum Master agent — ReAct loop.

The LLM orchestrates: it calls tools (get_ticket / get_participants /
get_votes / get_discussion / reveal / add_note / whisper /
start_discussion / propose / commit_estimate) to fetch data and record
decisions. Python only provides tools, guards, and transport.

Ollama is a HARD dependency: if the LLM is unreachable, agent_step raises
and the session does not proceed.

Graph: agent <-> tools (ToolNode) until the model answers without a tool
call. Session events arrive as HumanMessages; the agent's final text is
read back from state["discussion"].
"""
from __future__ import annotations

import json
import os
import re
import uuid
from typing import Annotated, TypedDict

from langchain_core.messages import SystemMessage
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode, tools_condition

from app.agent.prompts import SYSTEM_PROMPT
from app.agent.tools import TOOLS
from app.models import Ticket

# ---------------------------------------------------------------------------
# LLM access (lazy)
# ---------------------------------------------------------------------------

_llm = None
_llm_checked = False


def _get_llm():
    """Return a ChatOllama client, or None if Ollama is unreachable."""
    global _llm, _llm_checked
    if _llm_checked:
        return _llm
    _llm_checked = True
    try:
        from langchain_ollama import ChatOllama

        base_url = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
        model = os.getenv("OLLAMA_MODEL", "llama3.1:8b")
        candidate = ChatOllama(model=model, base_url=base_url, temperature=0.3)
        # cheap probe — raises if Ollama is down
        candidate.invoke("ping")
        _llm = candidate
    except Exception:
        _llm = None
    return _llm


# ---------------------------------------------------------------------------
# ReAct agent
# ---------------------------------------------------------------------------

class AgentState(TypedDict, total=False):
    ticket: Ticket | None        # None in lobby/private scopes — no round open
    store: object                  # JiraClient — injected for commit_estimate
    votes: dict[str, int]          # voter -> points
    participants: list             # Participant objects in the room
    discussion_notes: list[str]    # reasoning the agent captured via add_note
    messages: Annotated[list, add_messages]
    discussion: str                # agent's latest spoken message
    proposed_points: int | None    # set by the propose tool
    proposed_comment: str | None   # comment draft the SM reviews pre-approve
    needs_discussion: bool         # set by the start_discussion tool
    reveal_votes: bool             # set by the reveal tool
    committed_points: int | None   # set by the commit_estimate tool
    whispers: list                 # private messages queued by whisper tool
    suggested_changes: list        # ticket field edits queued for SM review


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
            "Ollama is unreachable — the facilitator agent cannot run."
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
            "Ollama is unreachable — the facilitator agent cannot run."
        )
    return graph.invoke(state)
