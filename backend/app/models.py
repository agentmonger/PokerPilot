"""Pydantic models for tickets, votes, and planning-poker sessions."""
from __future__ import annotations

from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field


class TicketType(str, Enum):
    STORY = "Story"
    BUG = "Bug"
    TASK = "Task"
    SPIKE = "Spike"


class TicketStatus(str, Enum):
    BACKLOG = "Backlog"
    REFINEMENT = "Refinement"
    READY = "Ready"
    IN_PROGRESS = "In Progress"
    DONE = "Done"


class Ticket(BaseModel):
    """Mirrors the Jira issue fields we care about."""
    key: str
    summary: str
    description: str = ""
    type: TicketType = TicketType.STORY
    status: TicketStatus = TicketStatus.BACKLOG
    assignee: Optional[str] = None
    reporter: Optional[str] = None
    story_points: Optional[float] = None
    labels: list[str] = Field(default_factory=list)
    sprint: Optional[str] = None
    comments: list[str] = Field(default_factory=list)


class SessionPhase(str, Enum):
    LOBBY = "lobby"            # waiting for team to join / SM to start round
    VOTING = "voting"          # cards open
    REVEALED = "revealed"      # votes shown, agent discusses spread
    DISCUSSION = "discussion"  # outliers asked to justify; team discusses
    PROPOSED = "proposed"      # agent proposed an estimate, awaiting SM approval
    COMMITTED = "committed"    # estimate written back to ticket


FIBONACCI_DECK: list[int] = [1, 2, 3, 5, 8, 13, 21]


class Participant(BaseModel):
    name: str
    is_scrum_master: bool = False


class SessionState(BaseModel):
    """Serializable snapshot broadcast to every client in a room."""
    session_id: str
    ticket_key: str
    phase: SessionPhase = SessionPhase.LOBBY
    participants: list[Participant] = Field(default_factory=list)
    votes: dict[str, int] = Field(default_factory=dict)  # voter -> points
    discussion_notes: list[str] = Field(default_factory=list)  # reasoning during discussion
    proposed_points: Optional[int] = None
    agent_log: list[str] = Field(default_factory=list)   # agent messages for UI
    committed: bool = False


# ---------- WebSocket message envelopes ----------

class ClientMessage(BaseModel):
    """Everything a browser client can send."""
    action: str  # join | vote | start | approve | adjust | chat
    name: Optional[str] = None
    is_scrum_master: bool = False
    value: Optional[int] = None          # vote value or adjusted estimate
    text: Optional[str] = None           # free-text question to the agent


class ServerMessage(BaseModel):
    """Everything the server pushes to clients."""
    event: str   # state | agent | error | committed
    state: Optional[SessionState] = None
    message: Optional[str] = None
