"""Tools the facilitator agent can call.

Design rule: Python provides *capabilities + guards*; the LLM decides when
to use them. Read tools pull from graph state via InjectedState; write
tools return Commands that update state (and are validated — e.g. only
Fibonacci estimates are accepted).
"""
from __future__ import annotations

import statistics
from typing import Annotated

from langchain_core.messages import ToolMessage
from langchain_core.tools import InjectedToolCallId, tool
from langgraph.prebuilt import InjectedState
from langgraph.types import Command

from app.models import FIBONACCI_DECK


def _vote_str(votes: dict) -> str:
    return ", ".join(f"{v}: {p}" for v, p in votes.items())


@tool
def get_ticket(state: Annotated[dict, InjectedState]) -> str:
    """Fetch the ticket being estimated (key, summary, type, labels,
    description). Call this before presenting or analyzing."""
    t = state["ticket"]
    return (
        f"{t.key} — {t.summary}\n"
        f"Type: {t.type.value} | Labels: {', '.join(t.labels) or 'none'}\n"
        f"Description:\n{t.description}"
    )


@tool
def get_votes(state: Annotated[dict, InjectedState]) -> str:
    """Fetch current votes, per-voter list, average and spread."""
    votes = state.get("votes") or {}
    if not votes:
        return "No votes yet."
    values = list(votes.values())
    return (
        f"Votes: {_vote_str(votes)} | "
        f"average: {statistics.mean(values):.1f} | "
        f"spread: {max(values) - min(values)}"
    )


@tool
def get_discussion(state: Annotated[dict, InjectedState]) -> str:
    """Fetch what team members said while discussing the estimate."""
    notes = state.get("discussion_notes") or []
    return "\n".join(f"- {n}" for n in notes) if notes else "No discussion yet."


@tool
def start_discussion(
    state: Annotated[dict, InjectedState],
    tool_call_id: Annotated[str, InjectedToolCallId],
) -> Command:
    """Signal that the vote spread needs team discussion before proposing.
    Use when the highest and lowest voters clearly disagree — your next
    message should ask them to explain their reasoning."""
    return Command(
        update={
            "needs_discussion": True,
            "messages": [
                ToolMessage("Discussion requested.", tool_call_id=tool_call_id)
            ],
        }
    )


@tool
def propose(
    points: int,
    rationale: str,
    state: Annotated[dict, InjectedState],
    tool_call_id: Annotated[str, InjectedToolCallId],
) -> Command:
    """Propose a story-point estimate. `points` MUST be a Fibonacci value
    (1, 2, 3, 5, 8, 13, 21); `rationale` is your short reasoning for the team."""
    if points not in FIBONACCI_DECK:
        return Command(
            update={
                "messages": [
                    ToolMessage(
                        f"Rejected: {points} is not a Fibonacci value "
                        f"{FIBONACCI_DECK}. Call propose again with a valid "
                        f"number.",
                        tool_call_id=tool_call_id,
                    )
                ]
            }
        )
    return Command(
        update={
            "proposed_points": points,
            "needs_discussion": False,
            "messages": [
                ToolMessage(
                    f"Proposal of {points} SP recorded. Now tell the team "
                    f"your proposal and ask the Scrum Master to approve.",
                    tool_call_id=tool_call_id,
                )
            ],
        }
    )


TOOLS = [get_ticket, get_votes, get_discussion, start_discussion, propose]
