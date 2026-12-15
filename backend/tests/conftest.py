"""Shared fakes + helpers for the PokerPilot ws test suite.

Runs without Ollama, Jira or a browser: agent_step is stubbed to return
a canned "ok" result, sockets are FakeWS objects that record pushes,
and the Jira store is an in-memory dict. Test the protocol, not the IO.
"""
import asyncio
import json
import sys
import os
from typing import Optional

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# the suites pump far more messages per socket than a human — keep the
# abuse buckets off by default; test_edge_ratelimit sets real values
os.environ.setdefault("RATE_WS_MSG_RPM", "0")
os.environ.setdefault("RATE_WS_EXPENSIVE_RPM", "0")
os.environ.setdefault("RATE_SESSIONS_RPM", "0")
os.environ.setdefault("RATE_TICKETS_RPM", "0")
os.environ.setdefault("RATE_TRANSCRIBE_RPM", "0")
# room snapshots off for the suite — test_persist opts back in per-test
os.environ.setdefault("PERSIST_DIR", "")

import app.ws as ws_mod  # noqa: E402
from app.models import (  # noqa: E402
    ClientMessage,
    SessionPhase,
    Ticket,
    TicketType,
)
from app.ws import Meeting  # noqa: E402

run = asyncio.run


class FakeWS:
    """A WebSocket that records everything pushed to it."""

    def __init__(self):
        self.sent: list[dict] = []
        self.closed: Optional[int] = None
        self.accepted = False

    async def accept(self):
        self.accepted = True

    async def send_text(self, text: str):
        self.sent.append(json.loads(text))

    async def close(self, code: int = 1000, reason: str = ""):
        self.closed = code

    # --- query helpers -------------------------------------------------
    def msgs(self, event: str) -> list[dict]:
        return [m for m in self.sent if m.get("event") == event]

    def errors(self) -> list[str]:
        return [m["message"] for m in self.msgs("error")]

    def joined_name(self) -> Optional[str]:
        joined = self.msgs("joined")
        return joined[-1]["message"] if joined else None

    def clear(self):
        self.sent.clear()


class FakeStore:
    """In-memory JiraClient stand-in: serves tickets, records commits."""

    def __init__(self, tickets: Optional[list[Ticket]] = None):
        self._tickets = {
            t.key: t
            for t in (
                tickets
                if tickets is not None
                else [
                    Ticket(
                        key=f"SCRUM-{i}",
                        summary=f"Ticket {i}",
                        story_points=5.0 if i >= 4 else None,
                    )
                    for i in range(1, 6)
                ]
            )
        }
        self.commits: dict[str, float] = {}
        self.field_updates: list[tuple] = []

    def update_field(self, key: str, field: str, value: str) -> bool:
        self.field_updates.append((key, field, value))
        return True

    def create_issue(
        self, summary: str, description: str, issue_type: str
    ) -> Ticket:
        """Mint a TEST-n key — mirrors DemoStore/JiraRestClient so
        create calls can be exercised end to end."""
        n = len(self._tickets) + 1
        while f"TEST-{n}" in self._tickets:
            n += 1
        t = Ticket(
            key=f"TEST-{n}",
            summary=summary.strip(),
            description=description or "",
            type={
                "story": TicketType.STORY,
                "bug": TicketType.BUG,
            }.get((issue_type or "").lower(), TicketType.TASK),
        )
        self._tickets[t.key] = t
        return t

    def list_statuses(self) -> list[str]:
        return ["To Do", "In Progress", "In Review", "Done"]

    def list_tickets(self, query: Optional[str] = None) -> list[Ticket]:
        return list(self._tickets.values())

    def get_ticket(self, key: str) -> Optional[Ticket]:
        return self._tickets.get(key)

    def set_story_points(self, key: str, points: float) -> Optional[Ticket]:
        t = self._tickets.get(key)
        if t:
            t.story_points = points
            self.commits[key] = points
        return t

    def add_comment(self, key: str, body: str) -> Optional[Ticket]:
        t = self._tickets.get(key)
        if t:
            t.comments.append(body)
        return t


@pytest.fixture
def fake_agent(monkeypatch):
    """Stub agent_step — returns 'ok' discussion; keep_messages echoes
    the incoming history so _compact_history doesn't explode. Tests that
    need a specific result set meeting._mem's queue directly instead."""

    def _step(state):
        return {
            "discussion": "ok",
            "messages": state.get("messages", []),
        }

    monkeypatch.setattr(ws_mod, "agent_step", _step)
    # field-edit extraction hits the LLM — stub to "nothing found";
    # tests queue changes through meeting._queue_changes directly
    monkeypatch.setattr(
        ws_mod, "extract_ticket_changes", lambda *a, **k: []
    )
    # the pre-submit polish pass hits the LLM — stub to identity
    monkeypatch.setattr(
        ws_mod, "polish_field_updates", lambda key, values: values
    )


@pytest.fixture
def meeting(fake_agent) -> Meeting:
    return Meeting("sess1", FakeStore())


# ---------- protocol helpers ----------

def msg(action: str, **kw) -> ClientMessage:
    return ClientMessage(action=action, **kw)


async def connect(meeting: Meeting) -> FakeWS:
    ws = FakeWS()
    await meeting.connect(ws)
    return ws


async def join_as(
    meeting: Meeting,
    name: str,
    uid: Optional[str] = None,
    sm: bool = False,
) -> FakeWS:
    ws = await connect(meeting)
    await meeting.handle(ws, msg("join", name=name, uid=uid, is_scrum_master=sm))
    return ws


async def admit_all(meeting: Meeting, sm_ws: FakeWS) -> None:
    """Approve every pending join request."""
    while meeting.state.pending:
        await meeting.handle(
            sm_ws, msg("approve_join", name=meeting.state.pending[0])
        )


def names(meeting: Meeting) -> list[str]:
    return [p.name for p in meeting.state.participants]


def participant(meeting: Meeting, name: str):
    return next((p for p in meeting.state.participants if p.name == name), None)


async def stage(meeting: Meeting, ws: FakeWS, *keys: str) -> None:
    """Search + add_ticket: the two-step flow that lands tickets in the
    bucket — a search alone only fills the SM's private staging list."""
    await meeting.handle(ws, msg("search", text="project = SCRUM"))
    # the JQL translate + Jira fetch run in a background task — the
    # staging map isn't populated until it lands
    await drain(meeting)
    ws.clear()  # drop search_results/state pushes the test won't read
    for k in keys:
        await meeting.handle(ws, msg("add_ticket", key=k))


async def setup_round(
    meeting: Meeting, sm_ws: FakeWS, key: str = "SCRUM-1"
):
    """Stage a ticket in the bucket, discuss it, open voting on it."""
    await stage(meeting, sm_ws, key)
    await meeting.handle(sm_ws, msg("pick", key=key))
    # pick opens REFINING (discussion) — estimate moves to VOTING
    await meeting.handle(sm_ws, msg("estimate"))
    rnd = meeting._rounds[key]
    assert rnd.state.phase == SessionPhase.VOTING
    return rnd


async def drain(meeting: Meeting) -> None:
    """Let fire-and-forget facilitator tasks finish — turns run as
    background work now, so assertions that check their effects must
    drain first."""
    while meeting._bg_tasks:
        await asyncio.gather(*meeting._bg_tasks)
