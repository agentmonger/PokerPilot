"""Tools the facilitator agent can call.

Design rule: Python provides *capabilities + guards*; the LLM decides when
to use them. Read tools pull from graph state via InjectedState; write
tools return Commands that update state (and are validated — e.g. only
Fibonacci estimates are accepted).
"""
from __future__ import annotations

import os
import statistics
import uuid
from typing import Annotated

from langchain_core.messages import ToolMessage
from langchain_core.tools import InjectedToolCallId, tool
from langgraph.prebuilt import InjectedState
from langgraph.types import Command

from app.models import FIBONACCI_DECK, TicketChange


def _vote_str(votes: dict) -> str:
    return ", ".join(f"{v}: {p}" for v, p in votes.items())


def _msg(text: str, tool_call_id: str) -> dict:
    return {"messages": [ToolMessage(text, tool_call_id=tool_call_id)]}


@tool
def get_ticket(state: Annotated[dict, InjectedState]) -> str:
    """Fetch the ticket being estimated (key, summary, type, labels,
    description). Call this before presenting or analyzing."""
    t = state.get("ticket")
    if t is None:
        return (
            "No ticket selected yet — the Scrum Master picks one "
            "to open a round."
        )
    out = (
        f"{t.key} — {t.summary}\n"
        f"Type: {t.type.value} | Labels: {', '.join(t.labels) or 'none'}\n"
        f"Description:\n{t.description}"
    )
    if t.extra:
        # acceptance criteria / priority / per-project customs — the
        # fields that actually shape an estimate
        listed = "\n".join(
            f"  {k}: {v}" for k, v in list(t.extra.items())[:12]
        )
        out += f"\nOther fields:\n{listed}"
    if t.links:
        linked = ", ".join(
            f"{l.relation} {l.key}" for l in t.links[:8]
        )
        out += f"\nLinked: {linked}"
    return out


@tool
def get_participants(state: Annotated[dict, InjectedState]) -> str:
    """Fetch who is in the room: each participant's name, role
    (Scrum Master / team member) and whether they have voted. Use this
    to answer 'who are we waiting on' — Scrum Masters never vote."""
    participants = state.get("participants") or []
    if not participants:
        return "The room is empty."
    votes = state.get("votes") or {}
    lines = []
    for p in participants:
        role = "Scrum Master" if p.is_scrum_master else "voter"
        status = "— Scrum Masters don't vote" if p.is_scrum_master else (
            "voted" if p.name in votes else "pending"
        )
        lines.append(f"{p.name} ({role}): {status}")
    return "\n".join(lines)


@tool
def get_votes(state: Annotated[dict, InjectedState]) -> str:
    """Fetch current votes, per-voter list, average and spread. Do NOT
    disclose individual votes to the team before you call reveal."""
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
    """Fetch the reasoning you captured while the team discussed."""
    notes = state.get("discussion_notes") or []
    return "\n".join(f"- {n}" for n in notes) if notes else "No discussion yet."


@tool
def reveal(
    state: Annotated[dict, InjectedState],
    tool_call_id: Annotated[str, InjectedToolCallId],
) -> Command:
    """Reveal the votes to the team. Call once EVERY team member has voted —
    the call is rejected while anyone is still pending. You may then
    analyze the spread in the same turn (get_votes -> start_discussion or
    propose)."""
    participants = state.get("participants") or []
    votes = state.get("votes") or {}
    pending = [
        p.name
        for p in participants
        if not p.is_scrum_master and p.name not in votes
    ]
    if pending:
        return Command(
            update=_msg(
                f"Cannot reveal — still waiting on: "
                f"{', '.join(pending)}. Wait for their votes.",
                tool_call_id,
            )
        )
    if not votes:
        return Command(
            update=_msg("Cannot reveal — no votes have been cast yet.",
                        tool_call_id)
        )
    return Command(
        update={
            "reveal_votes": True,
            **_msg("Votes revealed to the team.", tool_call_id),
        }
    )


@tool
def add_note(
    note: str,
    state: Annotated[dict, InjectedState],
    tool_call_id: Annotated[str, InjectedToolCallId],
) -> Command:
    """Capture a team member's substantive reasoning about the estimate —
    call this when someone explains WHY they voted high or low (complexity,
    risk, unknowns). Skip greetings and small talk. Prefix with the
    speaker's name, e.g. 'Dev1: touches infra and ops'."""
    notes = list(state.get("discussion_notes") or [])
    notes.append(note)
    return Command(
        update={
            "discussion_notes": notes,
            **_msg(f"Note captured: {note}", tool_call_id),
        }
    )


@tool
def whisper(
    name: str,
    message: str,
    state: Annotated[dict, InjectedState],
    tool_call_id: Annotated[str, InjectedToolCallId],
) -> Command:
    """Send `message` privately to ONE participant — the rest of the room
    does not see it. Use for off-topic replies, personal corrections, or
    anything that doesn't concern the whole team. `name` must be a
    participant currently in the room."""
    names = [p.name for p in (state.get("participants") or [])]
    if name not in names:
        return Command(
            update=_msg(
                f"Rejected: no participant named '{name}'. "
                f"In the room: {', '.join(names) or 'nobody'}.",
                tool_call_id,
            )
        )
    whispers = list(state.get("whispers") or [])
    whispers.append({"to": name, "text": message})
    return Command(
        update={
            "whispers": whispers,
            **_msg(f"Private message queued for {name}.", tool_call_id),
        }
    )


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
            **_msg("Discussion requested.", tool_call_id),
        }
    )


@tool
def propose(
    points: int,
    rationale: str,
    state: Annotated[dict, InjectedState],
    tool_call_id: Annotated[str, InjectedToolCallId],
    comment: str = "",
) -> Command:
    """Propose a story-point estimate. `points` MUST be a Fibonacci value
    (1, 2, 3, 5, 8, 13, 21); `rationale` is your short reasoning for the
    team; `comment` is the ticket comment you intend to post on commit —
    the Scrum Master reviews it BEFORE approving, so compose it now
    (the vote spread and deciding factors, short)."""
    if points not in FIBONACCI_DECK:
        return Command(
            update=_msg(
                f"Rejected: {points} is not a Fibonacci value "
                f"{FIBONACCI_DECK}. Call propose again with a valid "
                f"number.",
                tool_call_id,
            )
        )
    return Command(
        update={
            "proposed_points": points,
            "proposed_comment": comment,
            "needs_discussion": False,
            **_msg(
                f"Proposal of {points} SP recorded. Now tell the team "
                f"your proposal and ask the Scrum Master to approve.",
                tool_call_id,
            ),
        }
    )


@tool
def commit_estimate(
    points: int,
    comment: str,
    state: Annotated[dict, InjectedState],
    tool_call_id: Annotated[str, InjectedToolCallId],
) -> Command:
    """Write the final estimate to the ticket: sets story_points and adds
    `comment` as the ticket comment. Call this ONLY after the Scrum Master
    approves or adjusts your proposal."""
    if points not in FIBONACCI_DECK:
        return Command(
            update=_msg(
                f"Rejected: {points} is not a Fibonacci value "
                f"{FIBONACCI_DECK}. Call commit_estimate again with a "
                f"valid number.",
                tool_call_id,
            )
        )
    ticket = state["ticket"]
    store = state["store"]
    store.set_story_points(ticket.key, points)
    # the comment is the model's own summary — posted as written; the
    # length guidance lives in the tool description, not enforcement
    store.add_comment(ticket.key, comment)
    return Command(
        update={
            "committed_points": points,
            **_msg(
                f"Committed {points} SP to {ticket.key}. Announce it "
                f"to the team.",
                tool_call_id,
            ),
        }
    )


_FIELD_ALIASES = {
    "summary": "summary",
    "title": "summary",
    "name": "summary",
    "description": "description",
    "desc": "description",
    "labels": "labels",
    "label": "labels",
    "tag": "labels",
    "tags": "labels",
}


@tool
def suggest_ticket_change(
    field: str,
    value: str,
    reason: str,
    state: Annotated[dict, InjectedState],
    tool_call_id: Annotated[str, InjectedToolCallId],
) -> Command:
    """Propose an edit to a ticket field: queued for Scrum Master
    review — this tool writes NOTHING to Jira. The SM sees the proposal
    and approves or rejects it. Call this when the discussion reveals
    the ticket itself is wrong (description incomplete, summary off,
    missing label). `field`: summary | description | labels — aliases
    work too (title→summary, tag→labels). `value`: the proposed new
    content (labels as comma-separated text)."""
    # humans and small models say "title"/"tag" — normalize so a
    # legitimate request isn't bounced just for vocabulary
    raw_field = (field or "").strip().lower()
    norm = _FIELD_ALIASES.get(raw_field)
    if norm is None:
        return Command(
            update=_msg(
                f"Rejected: '{raw_field}' is not editable — only "
                "summary, description and labels. Propose it in "
                "the commit comment instead.",
                tool_call_id,
            )
        )
    ticket = state.get("ticket")
    if ticket is None:
        return Command(
            update=_msg(
                "No ticket is open — changes can only be proposed "
                "inside a round.",
                tool_call_id,
            )
        )
    change = TicketChange(
        id=uuid.uuid4().hex[:8],
        ticket_key=ticket.key,
        field=norm,
        value=value,
        reason=reason or "",
    )
    changes = list(state.get("suggested_changes") or [])
    changes.append(change.model_dump())
    return Command(
        update={
            "suggested_changes": changes,
            **_msg(
                f"Proposed {norm} update on {ticket.key} queued for "
                "the Scrum Master — announce it briefly.",
                tool_call_id,
            ),
        }
    )


# the comment budget lives in the tool's own description — that's the
# text the model reads when deciding what to write. Configurable via
# JIRA_COMMENT_LIMIT; instruction only, the comment posts as written.
_COMMENT_LIMIT = int(os.getenv("JIRA_COMMENT_LIMIT", "280"))
commit_estimate.description += (
    f" Write the comment yourself — keep it under {_COMMENT_LIMIT} "
    "characters: the vote spread and the deciding factors, nothing else."
)


TOOLS = [
    get_ticket,
    get_participants,
    get_votes,
    whisper,
    get_discussion,
    reveal,
    add_note,
    start_discussion,
    propose,
    commit_estimate,
    suggest_ticket_change,
]
