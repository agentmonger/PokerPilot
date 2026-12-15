# Copyright (C) 2026 PokerPilot contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Pydantic models for tickets, votes, and planning-poker sessions."""
from __future__ import annotations

from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field


class TicketType(str, Enum):
    STORY = "Story"
    BUG = "Bug"
    TASK = "Task"
    SUB_TASK = "Sub-task"
    SPIKE = "Spike"


class TicketStatus(str, Enum):
    BACKLOG = "Backlog"
    TO_DO = "To Do"
    REFINEMENT = "Refinement"
    READY = "Ready"
    IN_PROGRESS = "In Progress"
    IN_REVIEW = "In Review"
    DONE = "Done"


class LinkedTicket(BaseModel):
    """An issue link — `relation` is the human direction as Jira phrases
    it from this ticket's POV ("blocks", "is blocked by", "relates to")."""
    relation: str
    key: str
    summary: str
    status: str


class Ticket(BaseModel):
    """Mirrors the Jira issue fields we care about."""
    key: str
    summary: str
    url: Optional[str] = None
    description: str = ""
    type: TicketType = TicketType.STORY
    status: TicketStatus = TicketStatus.BACKLOG
    assignee: Optional[str] = None
    reporter: Optional[str] = None
    story_points: Optional[float] = None
    labels: list[str] = Field(default_factory=list)
    sprint: Optional[str] = None
    comments: list[str] = Field(default_factory=list)
    links: list[LinkedTicket] = Field(default_factory=list)
    # every other Jira field this instance exposes — rendered by name:
    # "Acceptance Criteria", "Priority", "Project"... per-project/issue-
    # type custom fields land here without needing a schema change
    extra: dict[str, str] = Field(default_factory=dict)


class TicketChange(BaseModel):
    """An agent-proposed edit to the ticket — queued for SM review,
    only applied to Jira after explicit approval."""
    id: str
    ticket_key: str
    field: str          # summary | description | labels
    value: str
    reason: str = ""


class SessionPhase(str, Enum):
    REFINING = "refining"      # opened for discussion, cards hidden
    VOTING = "voting"          # cards open
    REVEALED = "revealed"      # votes shown, agent discusses spread
    DISCUSSION = "discussion"  # outliers asked to justify; team discusses
    PROPOSED = "proposed"      # agent proposed an estimate, awaiting SM approval
    COMMITTED = "committed"    # estimate written back to ticket


FIBONACCI_DECK: list[int] = [1, 2, 3, 5, 8, 13, 21]


class Participant(BaseModel):
    name: str
    is_scrum_master: bool = False
    # per-tab identity token — distinguishes a real reconnect (same uid)
    # from a different person typing an already-taken name (suffix them).
    # Never broadcast — a leaked uid would let a stranger reattach
    uid: Optional[str] = Field(default=None, exclude=True)


class RoundState(BaseModel):
    """One ticket's estimation round inside a session — its own phase
    machine, votes and facilitator memory."""
    ticket_key: str
    phase: SessionPhase = SessionPhase.REFINING
    votes: dict[str, int] = Field(default_factory=dict)  # voter -> points
    discussion_notes: list[str] = Field(default_factory=list)
    proposed_points: Optional[int] = None
    proposed_comment: Optional[str] = None  # the comment draft shown to the SM
    agent_log: list[str] = Field(default_factory=list)   # agent messages for UI
    last_chat_at: Optional[float] = None     # idle cue for "ready to review"
    idle_review_sec: float = 45.0            # env-tunable threshold for it
    committed: bool = False
    closed: bool = False
    # unix seconds — the SM's timebox. One deadline rides the broadcast;
    # clients count down locally, a sleeper task fires the nudge
    timer_ends_at: Optional[float] = None           # SM ended the round (committed or not)
    # a spread-analysis turn is in flight — the UI shows a thinking cue
    # between reveal and proposal instead of dead silence
    analyzing: bool = False


class SessionState(BaseModel):
    """The meeting: participants + ticket pool + rounds. Broadcast to
    every client on each state event."""
    session_id: str
    participants: list[Participant] = Field(default_factory=list)
    # the bucket — tickets the SM staged for discussion; search results
    # stay SM-private until `add_ticket` promotes one here
    tickets: list[Ticket] = Field(default_factory=list)
    last_query: str = ""                    # JQL the SM last ran
    active_ticket: Optional[str] = None     # ticket with an open round
    rounds: dict[str, RoundState] = Field(default_factory=dict)
    agent_log: list[str] = Field(default_factory=list)  # session-level lines
    # name of a participant the SM offered the role to — they must accept
    delegate_offer: Optional[str] = None
    # ticket edits the agent proposed during discussion — nothing writes
    # to Jira until the SM approves each change
    proposed_changes: list[TicketChange] = Field(default_factory=list)
    # join requests awaiting SM approval — nobody joins a live meeting
    # unannounced (first joiner/leaderless sessions join directly)
    pending: list[str] = Field(default_factory=list)


# ---------- WebSocket message envelopes ----------

class ClientMessage(BaseModel):
    """Everything a browser client can send."""
    # join | search | add_ticket | create_ticket | pick | close |
    # remove | clear | vote | approve | adjust | propose | chat |
    # delegate | accept_delegate | decline_delegate | claim_sm | kick |
    # approve_join | deny_join | revote | timer | end_session
    action: str
    name: Optional[str] = None
    uid: Optional[str] = None             # join: per-tab identity token
    is_scrum_master: bool = False
    value: Optional[int] = None          # vote value or adjusted estimate
    text: Optional[str] = None           # chat/search text; review edits
                                         # (approve_change value, commit
                                         # comment on approve/adjust)
    ask: bool = False                  # search: translate via LLM first
    pm: bool = False                   # chat: private 1:1 with the facilitator
    post_jira: bool = False            # end_session: also post wrap-up
                                       # comments to the estimated tickets
    key: Optional[str] = None            # pick: round ticket; add_ticket:
                                         # result key to stage in bucket
    values: Optional[dict] = None        # submit_changes {id: edited};
                                         # create_ticket {summary, desc,
                                         # issue_type}
    dropped: Optional[list] = None       # submit_changes: rejected ids


class ServerMessage(BaseModel):
    """Everything the server pushes to clients."""
    # state | agent | error | committed | whisper | joined |
    # search_results | session_ended
    event: str
    state: Optional[SessionState] = None
    message: Optional[str] = None
    # search_results: SM-private staging list — never broadcast, only
    # `add_ticket` promotes one of these into the shared bucket
    tickets: Optional[list[Ticket]] = None
    # session_ended: everyone who joined during the session's life —
    # the wrap-up screen credits leavers too, not just the final roster
    names: Optional[list[str]] = None
