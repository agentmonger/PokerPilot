"""LangGraph Scrum Master agent — ReAct loop.

The LLM orchestrates: it calls tools (get_ticket / get_votes /
get_discussion / start_discussion / propose) to fetch data and record
decisions. Python only provides tools, guards, and transport.

Ollama is a HARD dependency: if the LLM is unreachable, agent_step raises
and the session does not proceed.

Graph: agent <-> tools (ToolNode) until the model answers without a tool
call. Session events arrive as HumanMessages; the agent's final text is
read back from state["discussion"].
"""
from __future__ import annotations

import os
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
    ticket: Ticket
    store: object                  # JiraClient — injected for commit_estimate
    votes: dict[str, int]          # voter -> points
    participants: list             # Participant objects in the room
    discussion_notes: list[str]    # reasoning the agent captured via add_note
    messages: Annotated[list, add_messages]
    discussion: str                # agent's latest spoken message
    proposed_points: int           # set by the propose tool
    needs_discussion: bool         # set by the start_discussion tool
    reveal_votes: bool             # set by the reveal tool
    committed_points: int          # set by the commit_estimate tool


def _agent_node(state: AgentState) -> dict:
    resp = _get_llm().bind_tools(TOOLS).invoke(
        [SystemMessage(SYSTEM_PROMPT)] + state["messages"]
    )
    update = {"messages": [resp]}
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


def agent_step(state: AgentState) -> AgentState:
    """Run one agent turn for a session event. Raises if the LLM is
    unreachable — the application cannot run without it."""
    if _get_llm() is None:
        raise RuntimeError(
            "Ollama is unreachable — the facilitator agent cannot run."
        )
    return graph.invoke(state)
