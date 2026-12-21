# Copyright (C) 2026 PokerPilot contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Sessions and rooms.

A SESSION is the meeting: participants join once via the invite link,
the Scrum Master searches Jira inside it, and each ticket gets its own
ROUND — a ticket-bound estimation sub-session with its own facilitator
memory. Closing a round returns everyone to the shared ticket list; the
session keeps a summary of every covered ticket.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import secrets
import time
from typing import Optional

from fastapi import WebSocket

from langchain_core.messages import HumanMessage

from app import persist
from app.agent import agent_step
from app.agent.graph import (
    AgentState,
    extract_ticket_changes,
    generate_session_farewell,
    polish_field_updates,
)
from app.jira import JiraClient
from app.ratelimit import RateLimiter
from app.models import (
    ClientMessage,
    FIBONACCI_DECK,
    Participant,
    RoundState,
    ServerMessage,
    SessionPhase,
    SessionState,
    Ticket,
    TicketChange,
)

log = logging.getLogger(__name__)

# ---- input + growth bounds ----------------------------------------------
# Everything a client sends lands in state broadcasts; unbounded strings
# would let one participant balloon every other client's payload.
MAX_NAME_LEN = 40
MAX_TEXT_LEN = 4000      # chat / field-change values
MAX_QUERY_LEN = 500      # search text, ticket keys, change ids
MAX_SUMMARY_LEN = 255    # Jira's hard limit on issue summaries
_LOG_CAP = 500           # agent_log entries kept + broadcast per event
_MAX_PENDING = 20        # join requests queued on the SM at once
_MAX_SOCKETS = 100       # live sockets per room (pending + members)
_MAX_MEMBERS = 64        # admitted participants per room
_MAX_RESULTS = 512       # SM's staging map — one sloppy JQL can return
                         # thousands of rows; keep the newest keys only

# actions that fan out to the LLM or Jira — one bored socket must not be
# able to spin paid/slow calls; these get a tighter bucket than the rest
_EXPENSIVE = frozenset(
    {
        "search", "chat", "pick", "close", "propose", "approve",
        "adjust", "estimate", "revote", "review", "submit_changes",
        "approve_change", "reject_change", "kick", "end_session",
        "create_ticket",
    }
)


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


# tuning knobs read lazily — main.py loads .env AFTER importing this
# module, so import-time getenv would see defaults only. Lazy reads also
# mean edits take effect without a restart.
def _history_turns() -> int:
    """Event-turns of conversation the agent keeps — older turns drop so
    the prompt doesn't grow O(n) over a session."""
    return int(_env_float("AGENT_HISTORY_TURNS", 8))


def _chat_debounce() -> float:
    """Seconds of chat quiet before queued messages flush as ONE turn."""
    return _env_float("CHAT_DEBOUNCE_SEC", 2.0)


def _to_jql(text: str) -> str:
    """Plain words -> summary search; JQL operators -> pass through."""
    if re.search(r"[=~()]|\s(in|and|or|not|is)\s", text, re.I):
        return text
    return f'summary ~ "{text.replace(chr(34), "")}"'


def _vote_summary(rnd: "Round") -> str:
    """'edge=2, sam=5' — actual votes injected into agent events so the
    model analyzes REAL data instead of inventing a spread."""
    return ", ".join(f"{n}={v}" for n, v in rnd.state.votes.items())


def _wrapup_comment(session_id: str, sm_name: str, rnd: "Round") -> str:
    """The audit-trail comment posted to a committed ticket at session
    end — HOW the estimate was reached, not the estimate itself (the
    commit already wrote SP + comment; repeating them double-posts)."""
    lines = [
        f"Planning-poker session {session_id} — estimated at "
        f"{rnd.state.proposed_points} SP (closed by {sm_name}).",
    ]
    if rnd.state.votes:
        lines.append(f"Votes: {_vote_summary(rnd)}")
    notes = rnd.state.discussion_notes[-10:]
    if notes:
        lines.append("Discussion notes:")
        lines += [f"- {n}" for n in notes]
    return "\n".join(lines)


def _apply_field_to_ticket(ticket: Ticket, field: str, value: str) -> None:
    """Mirror an approved Jira field write onto the in-memory ticket —
    labels merge (the Jira write unions them), other fields replace.
    Without this the agent reads the stale field and re-proposes the
    same edit, and the peek view shows outdated data."""
    if field == "labels":
        ticket.labels = sorted(
            set(
                ticket.labels
                + [s.strip() for s in value.split(",") if s.strip()]
            )
        )
    else:
        setattr(ticket, field, value)


def _commit_comment_note(text: Optional[str]) -> str:
    """msg.text = the SM's finalized comment from the review modal —
    told verbatim so commit_estimate posts exactly what was signed."""
    edited = (text or "").strip()
    return (
        f' The Scrum Master finalized the ticket comment — post it '
        f'verbatim via commit_estimate: "{edited}"'
        if edited
        else ""
    )


class _AgentMemory:
    """One scope of facilitator memory — the meeting lobby OR one ticket
    round. Owns the LangGraph message history, compaction and whisper
    redaction; shared by Meeting and Round so both can run turns."""

    def __init__(self, ticket, store, whisper):
        self._agent: AgentState = {
            "ticket": ticket,      # None in meeting scope — no ticket yet
            "store": store,
            "messages": [],
        }
        self._scrub_idx = 0  # messages before this index are whisper-clean
        self._whisper = whisper  # async (name, text) -> deliver privately

    async def turn(
        self,
        text: str,
        *,
        votes: dict | None = None,
        notes: list | None = None,
        participants: list,
        phase: str,
    ) -> dict:
        """Feed one event to the facilitator agent. The agent fetches
        whatever data it needs via tools and replies."""
        self._agent["votes"] = votes or {}
        self._agent["participants"] = participants
        self._agent["discussion_notes"] = notes or []
        # per-turn decision flags — set fresh by the agent's tool calls
        self._agent["needs_discussion"] = False
        self._agent["committed_points"] = None
        self._agent["proposed_points"] = None
        self._agent["proposed_comment"] = None
        self._agent["whispers"] = []
        self._agent["messages"] = [
            *self._agent.get("messages", []),
            # phase context keeps the agent grounded — without it the
            # model guesses whether we're voting, discussing or done
            HumanMessage(f"[phase: {phase}] {text}"),
        ]
        self._compact_history()
        result = await asyncio.to_thread(agent_step, self._agent)
        self._agent["messages"] = result.get(
            "messages", self._agent["messages"]
        )
        spoke = result.get("discussion") or result.get("whispers")
        if not spoke:
            # the model ended its turn without speaking — nudge it once
            retry: AgentState = {
                **self._agent,
                "messages": [
                    *self._agent["messages"],
                    HumanMessage(
                        "You stayed silent — address the team now."
                    ),
                ],
            }
            result = await asyncio.to_thread(agent_step, retry)
            self._agent["messages"] = result.get(
                "messages", self._agent["messages"]
            )
        if not result.get("discussion") and not result.get("whispers"):
            raise RuntimeError("The facilitator produced no response.")
        # the model sometimes echoes the event envelope back ("[phase:
        # voting] edge: ..." or "[chat — opinion, not a vote] ...") —
        # strip metadata before it reaches the log
        if result.get("discussion"):
            result["discussion"] = re.sub(
                r"^\s*\[(phase|chat)[^\]]*\]\s*", "", result["discussion"]
            )
        # private messages the agent chose to send via whisper
        for w in result.get("whispers") or []:
            await self._whisper(w["to"], w["text"])
        if result.get("whispers"):
            self._scrub_whispers()
        return result

    def _compact_history(self) -> None:
        """Drop all but the last N event-turns (AGENT_HISTORY_TURNS). Cuts only at
        HumanMessage boundaries — each event starts a turn, so tool-call
        chains (AI tool_calls -> ToolMessage results) are never split."""
        msgs = self._agent.get("messages") or []
        human_idx = [
            i for i, m in enumerate(msgs) if m.type == "human"
        ]
        keep = _history_turns()
        if len(human_idx) <= keep:
            return
        cut = human_idx[-keep]
        self._agent["messages"] = msgs[cut:]
        self._scrub_idx = max(0, self._scrub_idx - cut)

    def _scrub_whispers(self) -> None:
        """Redact whisper contents from the agent's message history —
        the model can't leak private text to the room on a later turn
        (e.g. echoing it in a join greeting) if it can't re-read it.
        Only scans the tail: everything before _scrub_idx is already
        clean, so each message is visited once, not every turn."""
        msgs = self._agent.get("messages") or []
        for i in range(self._scrub_idx, len(msgs)):
            tcs = getattr(msgs[i], "tool_calls", None)
            if not tcs or not any(
                t.get("name") == "whisper" for t in tcs
            ):
                continue
            msgs[i] = msgs[i].model_copy(
                update={
                    "tool_calls": [
                        {
                            **t,
                            "args": {
                                **t.get("args", {}),
                                "message": "<private>",
                            },
                        }
                        if t.get("name") == "whisper"
                        else t
                        for t in tcs
                    ]
                }
            )
        self._scrub_idx = len(msgs)


class Round:
    """One ticket's estimation round — its own phase machine and
    facilitator memory. Participants/broadcast live on the Meeting."""

    def __init__(self, ticket: Ticket, store: JiraClient, meeting: "Meeting"):
        self.state = RoundState(ticket_key=ticket.key)
        self.ticket = ticket
        self._store = store
        self._meeting = meeting
        self._mem = _AgentMemory(ticket, store, meeting._whisper)
        # raw chat collected during this round — the field-edit
        # extractor reads the WHOLE discussion at the review moment
        # instead of the agent guessing per message
        self._chat_log: list[str] = []
        self._chat_extracted = 0

    async def _agent_turn(self, text: str) -> dict:
        result = await self._mem.turn(
            self._meeting._pending_changes_text(self.ticket.key) + text,
            votes=self.state.votes,
            notes=self.state.discussion_notes,
            participants=self._meeting.state.participants,
            phase=self.state.phase.value,
        )
        # add_note may have appended — the agent owns what gets captured
        self.state.discussion_notes = result.get(
            "discussion_notes", self.state.discussion_notes
        )
        return result

    async def push_agent(self, text: str | None) -> None:
        if not text:
            return  # whisper-only turns produce no public message
        self.state.agent_log.append(text)
        # the log rides every state broadcast — bound it so a long
        # session can't grow each client's payload without limit
        if len(self.state.agent_log) > _LOG_CAP:
            del self.state.agent_log[:-_LOG_CAP]
        await self._meeting._broadcast(
            ServerMessage(
                event="agent", message=text, state=self._meeting.state
            )
        )

    # ---------- round-level outcomes ----------

    def _apply_result(self, result: dict) -> bool:
        """Advance the phase machine from the agent's decisions.
        Returns True if the round reached COMMITTED."""
        if result.get("needs_discussion"):
            self.state.phase = SessionPhase.DISCUSSION
        elif result.get("proposed_points") is not None:
            self.state.proposed_points = result["proposed_points"]
            self.state.phase = SessionPhase.PROPOSED
        if result.get("proposed_comment"):
            self.state.proposed_comment = result["proposed_comment"]
        if result.get("committed_points") is not None:
            self.state.proposed_points = result["committed_points"]
            self.state.phase = SessionPhase.COMMITTED
            self.state.committed = True
            return True
        return False


class Meeting:
    """One estimation session: participants, the ticket pool, and the
    per-ticket rounds. Owns connections, broadcast and routing."""

    def __init__(self, session_id: str, store: JiraClient):
        self.state = SessionState(session_id=session_id)
        self._store = store
        self._connections: dict[WebSocket, str] = {}  # ws -> participant name
        self._rounds: dict[str, Round] = {}           # ticket_key -> Round
        self._lock = asyncio.Lock()
        # agent turns serialize with EACH OTHER (shared facilitator
        # memory) but never under _lock — a slow model must not stall
        # votes/joins queued on the meeting lock
        self._agent_lock = asyncio.Lock()
        # fire-and-forget work (facilitator lines, commit turns) — tracked
        # so teardown/tests can drain instead of stranding half-run turns
        self._bg_tasks: set[asyncio.Task] = set()
        self._chat_pending: list[tuple[str, str]] = []
        self._chat_gen = 0  # debounce generation — superseded flushes exit
        # round key -> deadline of the running timer sleeper — re-arms
        # and restores compare deadlines, never spawn duplicates
        self._armed_timers: dict[str, float] = {}
        # join requests waiting on the SM: ws -> (name, uid, sm_flag)
        self._pending: dict[WebSocket, tuple[str, Optional[str], bool]] = {}
        # uids that were admitted before — a refresh/reconnect under a
        # known identity skips the approval queue (they're already in)
        self._known_uids: set[str] = set()
        # per-person 1:1 facilitator memories — private asks live in their
        # own scope so nothing private touches a shared log or memory
        self._private: dict[str, _AgentMemory] = {}
        # lobby-scope facilitator memory — answers questions before any
        # round opens ("what can I do here?"), separate from each round's
        self._mem = _AgentMemory(None, store, self._whisper)
        # (ticket_key, field) pairs the SM already applied or rejected —
        # extraction re-runs must not resurrect a decided card
        self._settled_changes: set[tuple] = set()
        # idle-room eviction reads this — updated on any activity
        self._last_active = time.time()
        # set once the SM ends the session — the room is frozen and new
        # connections are turned away; kept until the idle eviction
        # drops it (a final state stays reachable for stragglers' close)
        self._ended = False
        # every name ever admitted — the wrap-up credits people who
        # left early too, not just whoever is still connected
        self._attendance: set[str] = set()
        # debounced snapshot writer — push_state fires per broadcast,
        # so disk writes coalesce behind a short delay instead of
        # hitting the filesystem for every chat line
        self._save_task: Optional[asyncio.Task] = None
        # SM's private staging — every ticket search ever returned,
        # keyed for `add_ticket` lookup; never broadcast, so a bored
        # SM's queries can't leak into the shared session state
        self._results: dict[str, Ticket] = {}
        # search generation — a superseded query's results must never
        # clobber a newer one's (searches run off-lock now, so a slow
        # LLM translate could otherwise land over a newer fetch)
        self._search_seq = 0
        # per-socket abuse limits — a flood of messages (or of the ones
        # that spin LLM/Jira calls) gets throttled before it costs us
        self._msg_rl = RateLimiter(
            "RATE_WS_MSG_RPM", "RATE_WS_MSG_BURST", 240, 60
        )
        self._expensive_rl = RateLimiter(
            "RATE_WS_EXPENSIVE_RPM", "RATE_WS_EXPENSIVE_BURST", 40, 10
        )
        # last throttle notice per socket — over-limit messages drop
        # silently between notices so the limiter isn't an amplifier
        self._rl_notice: dict = {}

    async def _agent_turn(self, text: str) -> dict:
        return await self._mem.turn(
            f"{self._snapshot()}\n{text}",
            participants=self.state.participants,
            phase="meeting",
        )

    async def _locked_turn(
        self, target: "Meeting | Round", text: str
    ) -> dict:
        """One facilitator turn, serialized against every other turn —
        but never against the meeting lock, so model latency can't
        stall votes/joins queued on _lock."""
        async with self._agent_lock:
            return await target._agent_turn(text)

    def _spawn(self, coro) -> None:
        """Track a background task — teardown/tests drain via _bg_tasks."""
        t = asyncio.create_task(coro)
        self._bg_tasks.add(t)
        t.add_done_callback(self._bg_tasks.discard)

    def _say_later(self, rnd: "Round", text: str) -> None:
        """Fire-and-forget a facilitator line — the caller already
        broadcast the state change, so the model's framing is pure
        narration and lands whenever it lands."""

        async def go() -> None:
            try:
                result = await self._locked_turn(rnd, text)
                await rnd.push_agent(result["discussion"])
            except Exception:
                log.exception("background facilitator turn failed")

        self._spawn(go())

    def _queue_changes(self, changes: list) -> None:
        """Move extracted ticket edits into the session queue —
        state.proposed_changes is the single source of truth; the
        extractor only queues, the SM decides. One pending card per
        ticket+field: a re-run replaces the value with the newest
        merged text instead of piling up duplicate cards."""
        have = {c.id for c in self.state.proposed_changes}
        for c in changes:
            ch = c if isinstance(c, TicketChange) else TicketChange(**c)
            if ch.id in have:
                continue
            # applied or rejected is settled — a later extraction pass
            # must not resurrect a card the SM already decided on
            if (ch.ticket_key, ch.field) in self._settled_changes:
                continue
            existing = next(
                (
                    c2
                    for c2 in self.state.proposed_changes
                    if c2.ticket_key == ch.ticket_key
                    and c2.field == ch.field
                ),
                None,
            )
            if existing is not None:
                existing.value = ch.value
                existing.reason = ch.reason
            else:
                self.state.proposed_changes.append(ch)
                have.add(ch.id)

    async def _extract_changes(self, rnd: Round) -> None:
        """One-shot field-edit extraction over the round's collected
        chat — runs at review moments (propose/approve), only when new
        chat arrived since the last pass. Serialized under _agent_lock
        so concurrent review moments can't double-extract — model work
        is single-file anyway on one box."""
        if len(rnd._chat_log) == rnd._chat_extracted:
            return
        async with self._agent_lock:
            if len(rnd._chat_log) == rnd._chat_extracted:
                # another extraction queued ahead of us already ate
                # the new chat — nothing left to do
                return
            try:
                changes = await asyncio.to_thread(
                    extract_ticket_changes, rnd._chat_log, rnd.ticket
                )
            except Exception:
                log.exception("field-edit extraction failed for %s",
                              rnd.ticket.key)
                return
            if changes is None:
                # no usable answer — leave the cursor so Review can retry
                return
            rnd._chat_extracted = len(rnd._chat_log)
            if changes:
                self._queue_changes(changes)
                await self.push_state()

    def _pending_changes_text(self, ticket_key: str) -> str:
        """Queued edits waiting on SM review — the agent reads this so a
        follow-up request merges with what's already queued instead of
        being treated as a duplicate or a blind overwrite."""
        pending = [
            c
            for c in self.state.proposed_changes
            if c.ticket_key == ticket_key
        ]
        if not pending:
            return ""
        listed = "; ".join(
            f"{c.field} -> '{c.value[:80]}'" for c in pending
        )
        return f"(queued edits pending SM review: {listed})\n"

    def _snapshot(self) -> str:
        """Ground-truth session state for the lobby agent — without it
        the model invents ticket numbers and selections that never
        happened ("you selected ticket #123")."""
        if self.state.tickets:
            listed = ", ".join(
                f'{t.key} "{t.summary[:40]}"'
                for t in self.state.tickets[:10]
            )
            pool = f"tickets listed: {listed}"
        else:
            pool = "no tickets searched yet"
        done = [
            f"{k} at {r.state.proposed_points} SP"
            for k, r in self._rounds.items()
            if r.state.closed
        ]
        tail = f"; estimated so far: {', '.join(done)}" if done else ""
        return (
            f"(session state: {pool}{tail}. No ticket round is open — "
            "the Scrum Master picks a listed ticket to start one.)"
        )

    # ---------- broadcast helpers ----------

    async def _broadcast(self, msg: ServerMessage) -> None:
        """Push to ADMITTED participants only — sockets that connected
        but never joined (or sit in the approval queue) get nothing:
        session state carries Jira ticket data that isn't theirs."""
        dead: list[WebSocket] = []
        for ws, name in self._connections.items():
            if not name:
                continue
            try:
                await ws.send_text(msg.model_dump_json())
            except Exception:
                dead.append(ws)
        for ws in dead:
            self._connections.pop(ws, None)
        # every state-carrying event (state | agent | session_ended)
        # funnels through here — this is the snapshot trigger, so joins
        # and log lines that never call push_state still persist
        self._persist_soon()

    async def push_state(self) -> None:
        await self._broadcast(
            ServerMessage(event="state", state=self.state)
        )

    # ---------- persistence (PP-38) ----------

    def _persist_soon(self) -> None:
        """Schedule a snapshot — one pending write at a time; bursts of
        broadcasts fold into the next save."""
        if self._ended:
            return
        t = self._save_task
        if t is None or t.done():
            self._save_task = asyncio.create_task(self._persist_later())

    async def _persist_later(self) -> None:
        await asyncio.sleep(1.5)
        # end_session drops the file — don't resurrect it; and a room
        # with no live sockets keeps its LAST-LIVE snapshot instead:
        # teardown disconnects strip rosters/votes, so a write fired
        # during shutdown would overwrite good state with the ruins
        if self._ended or not self._connections:
            return
        payload = self._snapshot_payload()  # on the loop thread — no
        # await inside model_dump, so no coroutine can mutate state
        # mid-serialization and tear the snapshot
        try:
            await asyncio.to_thread(
                persist.save, self.state.session_id, payload
            )
        except Exception:
            # best-effort: a disk hiccup must never break the meeting
            log.exception(
                "persist failed for session %s", self.state.session_id
            )

    def _snapshot_payload(self) -> dict:
        """Everything needed to resume this room after a restart —
        deliberately NOT sockets, agent memory or search staging: a
        rehydrated Meeting re-grounds its facilitator from state."""
        return {
            "saved_at": time.time(),
            "last_active": self._last_active,
            "state": self.state.model_dump(mode="json"),
            "known_uids": sorted(self._known_uids),
            "attendance": sorted(self._attendance),
            "settled": [list(x) for x in self._settled_changes],
            # Participant.uid is excluded from state dumps (it must
            # never broadcast) but it IS the reconnect token — without
            # it a restored roster can't reattach returnees and _admit
            # renames them boss2/dev2 while ghost rows linger
            "participant_uids": {
                p.name: p.uid
                for p in self.state.participants
                if p.uid
            },
            # rounds outlive their bucket rows — a removed ticket's
            # round still needs its Ticket object on rehydrate
            "round_tickets": {
                k: r.ticket.model_dump(mode="json")
                for k, r in self._rounds.items()
            },
        }

    async def _send_error(self, ws: WebSocket, text: str) -> None:
        await ws.send_text(
            ServerMessage(event="error", message=text).model_dump_json()
        )

    async def _throttle_notice(self, ws: WebSocket, text: str) -> None:
        """Rate-limit feedback — sent at most once per 10s per socket.
        A flood that earns an error per dropped message is an
        amplifier, so between notices over-limit frames drop silently."""
        now = time.monotonic()
        last = self._rl_notice.get(ws)
        if last is not None and now - last < 10.0:
            return
        self._rl_notice[ws] = now
        await self._send_error(ws, text)

    async def _require_sm(
        self, ws: WebSocket, action: str
    ) -> Optional[str]:
        """Caller's name if they're the Scrum Master — else sends the
        standard denial and returns None so the caller bails."""
        name = self._connections.get(ws, "")
        if not self._is_sm(name):
            await self._send_error(
                ws, f"Only the Scrum Master can {action}."
            )
            return None
        return name

    async def _line(self, text: str) -> None:
        """Session-level log line (joins, picks, closes) — deterministic,
        no LLM. The facilitator only speaks inside rounds."""
        self.state.agent_log.append(text)
        if len(self.state.agent_log) > _LOG_CAP:
            del self.state.agent_log[:-_LOG_CAP]
        await self._broadcast(
            ServerMessage(event="agent", message=text, state=self.state)
        )

    async def _whisper(self, name: str, text: str) -> None:
        """Send an agent message to ONE participant's socket — never lands
        in any log, so the rest of the session never sees it."""
        for ws, n in self._connections.items():
            if n == name:
                try:
                    await ws.send_text(
                        ServerMessage(
                            event="whisper", message=text
                        ).model_dump_json()
                    )
                except Exception:
                    pass

    def _round(self) -> Optional[Round]:
        """The currently open round, if any."""
        key = self.state.active_ticket
        return self._rounds.get(key) if key else None

    # ---------- connection lifecycle ----------

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        # restored snapshots carry armed timer deadlines but their
        # sleeper tasks died with the last process — re-arm here, the
        # first place a live loop is guaranteed to exist
        self._resume_timers()
        if self._ended:
            # late arrival — the session is done; 4405 so the client
            # shows "ended" rather than the generic dead-session text
            await ws.close(code=4405)
            return
        if len(self._connections) >= _MAX_SOCKETS:
            # a room full of sockets is either an attack or a stadium —
            # either way this one isn't getting in
            await ws.close(code=4429)
            return
        # nothing is pushed here — a socket that never joins (or waits
        # in the approval queue) must not see session state; _broadcast
        # skips unnamed sockets, so the first data a client receives is
        # the state sent after their admission
        self._connections[ws] = ""
        self._last_active = time.time()

    async def disconnect(self, ws: WebSocket) -> None:
        self._last_active = time.time()
        # release this socket's throttle state — buckets keyed by ws
        # would otherwise pin the dead object until the room dies
        self._msg_rl.drop(ws)
        self._expensive_rl.drop(ws)
        self._rl_notice.pop(ws, None)
        # a socket waiting on SM approval just drops off the queue
        req = self._pending.pop(ws, None)
        if req is not None:
            self.state.pending = [r[0] for r in self._pending.values()]
            await self.push_state()
        name = self._connections.pop(ws, "")
        if not name:
            return
        if name in self._connections.values():
            # same identity still live on another socket (a stale socket's
            # close arriving after a reconnect) — keep them in the roster
            return
        if self.state.delegate_offer == name:
            self.state.delegate_offer = None
        await self._leave(name, f"{name} left the session.")

    async def _leave(self, name: str, event: str) -> None:
        """Remove a participant from the roster — drop their vote in the
        active round and tell the facilitator (or log a line in lobby)."""
        self.state.participants = [
            p for p in self.state.participants if p.name != name
        ]
        rnd = self._round()
        if rnd is not None:
            rnd.state.votes.pop(name, None)
            # if the leaver was the last pending voter, the remaining
            # votes are now complete — fold the reveal signal into the
            # same turn
            complete = False
            if rnd.state.phase == SessionPhase.VOTING:
                voters = [
                    p.name
                    for p in self.state.participants
                    if not p.is_scrum_master
                ]
                complete = bool(voters) and all(
                    n in rnd.state.votes for n in voters
                )
                if complete:
                    # reveal is mechanical — don't wait for the model to
                    # call it; inject the real values so it can't confabulate
                    rnd.state.phase = SessionPhase.REVEALED
                    rnd.state.analyzing = True
                    event += (
                        f" All votes are in: {_vote_summary(rnd)}. "
                        "Analyze the spread — start_discussion if it "
                        "needs talking through, or propose an estimate."
                    )
            # the roster change + any reveal broadcast NOW — the
            # narration turn is commentary and must not stall the room
            # behind model latency (a leaver shouldn't freeze everyone)
            await self.push_state()
            self._spawn(self._leave_turn(rnd, event, complete))
        else:
            await self._line(event)

    async def _leave_turn(
        self, rnd: "Round", event: str, complete: bool
    ) -> None:
        """The leaver narration / folded reveal analysis — lands when
        the model finishes; stale tool calls can't resurrect a wipe."""
        try:
            result = await self._locked_turn(rnd, event)
            if complete:
                if (
                    rnd.state.phase != SessionPhase.REVEALED
                    or rnd.state.closed
                    or self._ended
                ):
                    # a revote/close slipped in mid-turn — the
                    # wipe/close stands
                    return
                rnd.state.analyzing = False  # rides the agent broadcast
                rnd._apply_result(result)
            # not-complete turns are narration only — _apply_result has
            # nothing legitimate to apply from a leave event anyway
            await rnd.push_agent(result["discussion"])
        except Exception:
            log.exception("leave-narration turn failed")
        finally:
            # only the completing turn owns the flag — a plain leave
            # mustn't clear a concurrent analysis's cue
            if complete and rnd.state.analyzing:
                rnd.state.analyzing = False
                await self.push_state()

    # ---------- client actions ----------

    async def handle(self, ws: WebSocket, msg: ClientMessage) -> None:
        self._last_active = time.time()
        # throttle BEFORE the room lock — a flooding socket must not even
        # queue; expensive actions draw from a second, tighter bucket
        if not self._msg_rl.allow(ws):
            await self._throttle_notice(
                ws, "Slow down — too many messages, try again in a moment."
            )
            return
        if msg.action in _EXPENSIVE and not self._expensive_rl.allow(ws):
            await self._throttle_notice(
                ws, "Slow down — that action is rate-limited."
            )
            return
        async with self._lock:
            handler = {
                "join": self._join,
                "search": self._search,
                "add_ticket": self._add_ticket,
                "create_ticket": self._create_ticket,
                "pick": self._pick,
                "close": self._close,
                "remove": self._remove_ticket,
                "clear": self._clear_tickets,
                "vote": self._vote,
                "approve": self._approve,
                "adjust": self._adjust,
                "propose": self._propose,
                "chat": self._chat,
                "delegate": self._delegate,
                "accept_delegate": self._accept_delegate,
                "decline_delegate": self._decline_delegate,
                "claim_sm": self._claim_sm,
                "kick": self._kick,
                "end_session": self._end_session,
                "approve_join": self._approve_join,
                "deny_join": self._deny_join,
                "approve_change": self._approve_change,
                "reject_change": self._reject_change,
                "estimate": self._estimate,
                "revote": self._revote,
                "timer": self._timer,
                "review": self._review,
                "submit_changes": self._submit_changes,
            }.get(msg.action)
            if handler is None:
                await self._send_error(
                    ws, f"Unknown action: {msg.action}"
                )
                return
            await handler(ws, msg)

    def _is_sm(self, name: str) -> bool:
        return any(
            p.name == name and p.is_scrum_master
            for p in self.state.participants
        )

    # ---------- session-level actions ----------

    async def _join(self, ws: WebSocket, msg: ClientMessage) -> None:
        name = (msg.name or "").strip()
        if not name:
            await self._send_error(ws, "Join requires a name.")
            return
        if len(name) > MAX_NAME_LEN:
            await self._send_error(
                ws, f"Name too long — keep it under {MAX_NAME_LEN} "
                "characters."
            )
            return
        existing = self._participant(name)
        if existing is not None and existing.uid and existing.uid == msg.uid:
            # the same tab rejoining under its stored identity — reattach
            # the socket and keep the role; roles only change via delegation
            self._connections[ws] = name
            await ws.send_text(
                ServerMessage(
                    event="joined", message=name
                ).model_dump_json()
            )
            await self.push_state()
            return
        if any(p.is_scrum_master for p in self.state.participants) and (
            not msg.uid or msg.uid not in self._known_uids
        ):
            # a Scrum Master is present and this is a NEW identity —
            # every newcomer waits for approval. The SM sees the request
            # (and can ping an existing participant before deciding).
            if len(self._pending) >= _MAX_PENDING:
                await self._send_error(
                    ws, "The join queue is full — ask your Scrum Master."
                )
                return
            self._pending[ws] = (name, msg.uid, msg.is_scrum_master)
            self.state.pending = [r[0] for r in self._pending.values()]
            await self._line(
                f"{name} is asking to join — awaiting the Scrum Master."
            )
            return
        await self._admit(ws, name, msg.uid, msg.is_scrum_master)

    async def _admit(
        self,
        ws: WebSocket,
        name: str,
        uid: Optional[str],
        sm_flag: bool,
    ) -> bool:
        """Add a joiner to the roster — used by direct joins (creator,
        leaderless sessions) and SM-approved pending requests."""
        if len(self.state.participants) >= _MAX_MEMBERS:
            await self._send_error(ws, "This session is full.")
            return False
        if uid:
            self._known_uids.add(uid)
        taken = self._participant(name) is not None
        renamed_from = name if taken else None
        if renamed_from is not None:
            # a different person picked an occupied name — number them
            # (dev -> dev2) instead of merging into that identity
            i = 2
            while self._participant(f"{renamed_from}{i}") is not None:
                i += 1
            name = f"{renamed_from}{i}"
        # done AFTER the final name is known, and only at admit time —
        # a queued rename must not cost the member their seat
        prev = self._connections.get(ws, "")
        if prev and prev != name:
            # same socket re-joining under a different name — drop the stale
            # participant so it can't block "waiting on" forever
            self.state.participants = [
                p for p in self.state.participants if p.name != prev
            ]
            rnd = self._round()
            if rnd is not None:
                v = rnd.state.votes.pop(prev, None)
                if v is not None:
                    rnd.state.votes.setdefault(name, v)
        self._connections[ws] = name
        self._attendance.add(name)
        await ws.send_text(
            ServerMessage(event="joined", message=name).model_dump_json()
        )
        # the SM flag is honored only when the roster has no SM —
        # joiners can't self-promote while one exists, and a crafted
        # flag can't steal the role
        is_sm = sm_flag and not any(
            p.is_scrum_master for p in self.state.participants
        )
        self.state.participants.append(
            Participant(name=name, is_scrum_master=is_sm, uid=uid)
        )
        role = "Scrum Master" if is_sm else "team member"
        joined_as = f"{name} joined as {role}"
        if renamed_from is not None:
            joined_as += f" ({renamed_from} was already taken)"
        rnd = self._round()
        if rnd is not None:
            # broadcast the roster change FIRST — the facilitator's
            # greeting is an LLM call and must not hold the pending-card
            # clear + roster update hostage behind model latency
            await self.push_state()
            # ...and the greeting runs off-lock: while the model thinks,
            # the handler must not serialize votes/joins behind it
            self._say_later(rnd, f"{joined_as}.")
        else:
            await self._line(f"{joined_as}.")
        return True

    async def _approve_join(
        self, ws: WebSocket, msg: ClientMessage
    ) -> None:
        name = await self._require_sm(ws, "admit joiners")
        if name is None:
            return
        target = (msg.name or "").strip()
        sock, req = next(
            ((s, r) for s, r in self._pending.items() if r[0] == target),
            (None, None),
        )
        if sock is None or req is None:
            await self._send_error(
                ws, f"No pending join for {target}."
            )
            return
        self._pending.pop(sock)
        self.state.pending = [r[0] for r in self._pending.values()]
        if not await self._admit(sock, req[0], req[1], req[2]):
            # admit refused (e.g. room full) — the SM needs the fresh
            # pending list AND the reason; the joiner already got theirs
            await self._send_error(ws, "This session is full.")
            await self.push_state()

    async def _deny_join(
        self, ws: WebSocket, msg: ClientMessage
    ) -> None:
        name = await self._require_sm(ws, "admit joiners")
        if name is None:
            return
        target = (msg.name or "").strip()
        sock = next(
            (s for s, r in self._pending.items() if r[0] == target), None
        )
        if sock is None:
            await self._send_error(
                ws, f"No pending join for {target}."
            )
            return
        self._pending.pop(sock)
        self.state.pending = [r[0] for r in self._pending.values()]
        try:
            await sock.send_text(
                ServerMessage(
                    event="error",
                    message="The Scrum Master declined your join.",
                ).model_dump_json()
            )
            # close the denied socket — it was never admitted, so it
            # must not linger attached to the session (and its client
            # shows "removed" rather than retrying)
            await sock.close(code=4403)
        except Exception:
            pass
        await self._line(f"{target}'s join request was declined.")

    # ---------- proposed ticket changes ----------

    def _find_change(self, cid: str):
        return next(
            (c for c in self.state.proposed_changes if c.id == cid), None
        )

    async def _approve_change(self, ws: WebSocket, msg: ClientMessage) -> None:
        """SM approves a proposed ticket edit — writes it to Jira."""
        name = await self._require_sm(ws, "approve changes")
        if name is None:
            return
        ch = self._find_change((msg.key or "").strip())
        if ch is None:
            await self._send_error(ws, "No such proposed change.")
            return
        self.state.proposed_changes = [
            c for c in self.state.proposed_changes if c.id != ch.id
        ]
        self._settled_changes.add((ch.ticket_key, ch.field))
        # msg.text = the SM's edited value from the review modal —
        # the reviewed text is what gets written, not the agent's draft
        value = (msg.text or "").strip() or ch.value
        # the Jira write is a network call — off the lock; the card is
        # already gone and settled, only the write + line are pending
        self._spawn(self._approve_change_later(name, ch, value))

    async def _approve_change_later(
        self, name: str, ch: TicketChange, value: str
    ) -> None:
        try:
            ok = await asyncio.to_thread(
                self._store.update_field, ch.ticket_key, ch.field, value
            )
            if ok:
                # keep in-memory tickets in sync — otherwise the agent
                # reads the stale field and proposes the same change
                # again, and the peek view shows outdated data
                for t in (
                    [t for t in self.state.tickets if t.key == ch.ticket_key]
                    + [
                        r.ticket
                        for r in self._rounds.values()
                        if r.ticket.key == ch.ticket_key
                    ]
                ):
                    _apply_field_to_ticket(t, ch.field, value)
                await self._line(
                    f"{name} applied the {ch.field} update on "
                    f"{ch.ticket_key}."
                )
            else:
                await self._line(
                    f"Could not write {ch.field} to {ch.ticket_key} "
                    "in Jira."
                )
            await self.push_state()
        except Exception:
            log.exception("approve_change task failed")

    async def _reject_change(self, ws: WebSocket, msg: ClientMessage) -> None:
        """SM rejects a proposed ticket edit — drops it, no Jira write."""
        name = await self._require_sm(ws, "reject changes")
        if name is None:
            return
        ch = self._find_change((msg.key or "").strip())
        if ch is None:
            await self._send_error(ws, "No such proposed change.")
            return
        self.state.proposed_changes = [
            c for c in self.state.proposed_changes if c.id != ch.id
        ]
        self._settled_changes.add((ch.ticket_key, ch.field))
        await self._line(
            f"{name} rejected the {ch.field} update on {ch.ticket_key}."
        )
        await self.push_state()

    async def _search(self, ws: WebSocket, msg: ClientMessage) -> None:
        name = await self._require_sm(ws, "search tickets")
        if name is None:
            return
        text = (msg.text or "").strip()
        if len(text) > MAX_QUERY_LEN:
            await self._send_error(
                ws, f"Search text too long — keep it under "
                f"{MAX_QUERY_LEN} characters."
            )
            return
        if not text and msg.ask:
            return
        # the JQL translate is an LLM call and the fetch is Jira HTTP —
        # neither may hold the meeting lock; results arrive as a task
        self._search_seq += 1
        self._spawn(self._search_later(ws, text, msg.ask, self._search_seq))

    async def _search_later(
        self, ws: WebSocket, text: str, ask: bool, seq: int
    ) -> None:
        """JQL resolution + Jira fetch off the lock. The LLM translate
        serializes under _agent_lock like every other model call; a
        superseded query drops silently — last typed wins."""
        try:
            if not text:
                jql: str | None = None  # empty -> configured default JQL
            elif ask:
                from app.jira.nl_query import to_jql

                try:
                    statuses = await asyncio.to_thread(
                        self._store.list_statuses
                    )
                except Exception:
                    statuses = []

                def _check(j: str) -> str | None:
                    try:
                        if not self._store.list_tickets(j):
                            # an empty board is a rejection too — the
                            # model may have hallucinated a clause
                            return "matched no tickets"
                        return None
                    except Exception as e:
                        return str(e)

                try:
                    # LLM translate is blocking — thread it, serialized
                    # with every other model call so the LLM stays
                    # single-file. validate= gives the model one
                    # self-correction on bad JQL
                    async with self._agent_lock:
                        jql = await asyncio.to_thread(
                            to_jql, text, statuses=statuses,
                            validate=_check,
                        )
                except RuntimeError as e:
                    await self._send_error(ws, str(e))
                    return
            else:
                jql = _to_jql(text)
            try:
                tickets = await asyncio.to_thread(
                    self._store.list_tickets, jql
                )
            except Exception as e:
                await self._send_error(
                    ws, f"Ticket query failed ({jql}): {e}"
                )
                return
            if seq != self._search_seq:
                # a newer search already landed or is coming — stale
                # results must not clobber its staging list
                return
            # results are a PRIVATE staging list for the SM — they never
            # join state.tickets; `add_ticket` promotes one into the
            # bucket, which is the only ticket list the session sees. The
            # map accumulates so a result from an earlier search still
            # adds after a newer query replaced the visible list.
            self._results.update((t.key, t) for t in tickets)
            # dicts keep insertion order — drop the oldest staged keys so
            # a runaway backlog query can't pin thousands in memory
            for k in list(self._results)[:-_MAX_RESULTS]:
                del self._results[k]
            self.state.last_query = jql or "project backlog (default)"
            try:
                await ws.send_text(
                    ServerMessage(
                        event="search_results",
                        tickets=tickets,
                        message=self.state.last_query,
                    ).model_dump_json()
                )
            except Exception:
                pass  # searcher's socket died — last_query still pushes
            await self.push_state()  # last_query changed
        except Exception:
            log.exception("search task failed")

    async def _add_ticket(
        self, ws: WebSocket, msg: ClientMessage
    ) -> None:
        """Promote one search result into the shared bucket — the only
        path by which a searched ticket enters the session's discussion
        list. msg.key = a key from the SM's staging results."""
        name = await self._require_sm(ws, "add tickets")
        if name is None:
            return
        key = (msg.key or "").strip()
        if not key or len(key) > MAX_QUERY_LEN:
            await self._send_error(ws, "A ticket key is required.")
            return
        t = self._results.get(key)
        if t is None:
            await self._send_error(
                ws, f"{key} isn't in your search results — search again."
            )
            return
        if all(x.key != key for x in self.state.tickets):
            self.state.tickets.append(t)
            await self.push_state()

    async def _create_ticket(
        self, ws: WebSocket, msg: ClientMessage
    ) -> None:
        """SM files a NEW Jira issue from the session UI — discovered
        work mid-refinement shouldn't leave the room. Direct write (the
        SM IS the approver, no review queue); the ticket lands in the
        bucket so it can be picked and estimated like the rest.
        msg.values = {summary, description, issue_type}."""
        name = await self._require_sm(ws, "create tickets")
        if name is None:
            return
        vals = msg.values or {}
        summary = vals.get("summary")
        summary = summary.strip() if isinstance(summary, str) else ""
        if not summary:
            await self._send_error(ws, "A new ticket needs a summary.")
            return
        if len(summary) > MAX_SUMMARY_LEN:
            await self._send_error(
                ws, f"Summary too long — Jira caps it at "
                f"{MAX_SUMMARY_LEN} characters."
            )
            return
        description = vals.get("description")
        description = (
            description.strip() if isinstance(description, str) else ""
        )
        if len(description) > MAX_TEXT_LEN:
            await self._send_error(
                ws, f"Description too long — keep it under "
                f"{MAX_TEXT_LEN} characters."
            )
            return
        it = vals.get("issue_type")
        it = it.strip().title() if isinstance(it, str) else "Task"
        if it not in ("Story", "Bug", "Task"):
            it = "Task"
        # the Jira create is a network write — off the lock; the ticket
        # lands in the bucket when it lands
        self._spawn(self._create_later(ws, name, summary, description, it))

    async def _create_later(
        self,
        ws: WebSocket,
        name: str,
        summary: str,
        description: str,
        issue_type: str,
    ) -> None:
        try:
            t = await asyncio.to_thread(
                self._store.create_issue, summary, description, issue_type
            )
            if t is None:
                await self._send_error(
                    ws, "Could not create the ticket in Jira."
                )
                return
            if not any(x.key == t.key for x in self.state.tickets):
                self.state.tickets.append(t)
            # _line already carries the updated state in its broadcast
            await self._line(f"{name} created {t.key}: {t.summary}.")
        except Exception:
            log.exception("create ticket task failed")

    async def _remove_ticket(self, ws: WebSocket, msg: ClientMessage) -> None:
        name = await self._require_sm(ws, "prune the bucket")
        if name is None:
            return
        key = (msg.key or "").strip()
        rnd = self._rounds.get(key)
        closed_open = False
        if rnd is not None and not rnd.state.closed:
            # removing a ticket mid-estimation = close the round first —
            # the record stays in the summary, so dropping it is one
            # action but never silent
            rnd.state.closed = True
            rnd.state.analyzing = False
            rnd.state.timer_ends_at = None
            self._armed_timers.pop(key, None)
            closed_open = True
            if key == self.state.active_ticket:
                self.state.active_ticket = None
        self.state.tickets = [
            t for t in self.state.tickets if t.key != key
        ]
        # queued edits die with the ticket — approving one would write
        # to a Jira issue the session no longer tracks
        self.state.proposed_changes = [
            c for c in self.state.proposed_changes if c.ticket_key != key
        ]
        if closed_open:
            await self._line(
                f"{name} removed {key} from the bucket "
                "(its round is now closed)."
            )
        else:
            await self.push_state()

    async def _clear_tickets(
        self, ws: WebSocket, msg: ClientMessage
    ) -> None:
        name = await self._require_sm(ws, "clear the bucket")
        if name is None:
            return
        if any(not r.state.closed for r in self._rounds.values()):
            await self._send_error(
                ws, "A round is still open — close it first."
            )
            return
        # closed rounds keep their entry in rounds{} + session summary
        self.state.tickets = []
        self.state.proposed_changes = []
        await self.push_state()

    # ---------- Scrum Master role: offer / accept / claim ----------

    def _participant(self, name: str) -> Optional[Participant]:
        return next(
            (p for p in self.state.participants if p.name == name), None
        )

    async def _delegate(self, ws: WebSocket, msg: ClientMessage) -> None:
        """SM offers the role to another participant — they must accept."""
        name = await self._require_sm(ws, "delegate")
        if name is None:
            return
        target = (msg.name or "").strip()
        p = self._participant(target)
        if p is None or target == name:
            await self._send_error(
                ws, "Pick a joined participant to delegate to."
            )
            return
        if p.is_scrum_master:
            await self._send_error(
                ws, f"{target} is already a Scrum Master."
            )
            return
        # a new offer replaces any pending one
        self.state.delegate_offer = target
        await self._line(
            f"{name} offered the Scrum Master role to {target} — "
            "waiting for them to accept."
        )

    async def _accept_delegate(
        self, ws: WebSocket, msg: ClientMessage
    ) -> None:
        name = self._connections.get(ws, "")
        if self.state.delegate_offer != name:
            await self._send_error(
                ws, "No Scrum Master offer is waiting for you."
            )
            return
        # single-SM invariant: the nominee takes it, everyone else drops
        for p in self.state.participants:
            p.is_scrum_master = p.name == name
        self.state.delegate_offer = None
        await self._line(f"{name} is now the Scrum Master.")

    async def _decline_delegate(
        self, ws: WebSocket, msg: ClientMessage
    ) -> None:
        name = self._connections.get(ws, "")
        if self.state.delegate_offer != name:
            await self._send_error(
                ws, "No Scrum Master offer is waiting for you."
            )
            return
        self.state.delegate_offer = None
        await self._line(f"{name} declined the Scrum Master role.")

    async def _claim_sm(self, ws: WebSocket, msg: ClientMessage) -> None:
        """Fallback for a leaderless session (SM left without delegating):
        any joined participant can take the role — only when nobody is SM."""
        name = self._connections.get(ws, "")
        if self._participant(name) is None:
            await self._send_error(ws, "Join first, then claim.")
            return
        if any(p.is_scrum_master for p in self.state.participants):
            await self._send_error(
                ws, "A Scrum Master is already in the session — "
                "ask them to delegate."
            )
            return
        for p in self.state.participants:
            p.is_scrum_master = p.name == name
        await self._line(f"{name} took the Scrum Master role.")

    async def _kick(self, ws: WebSocket, msg: ClientMessage) -> None:
        """SM removes a participant — e.g. a stale duplicate from a dead
        tab. Their sockets close with 4403 so their client shows
        'removed' rather than silently reconnecting."""
        name = await self._require_sm(ws, "remove participants")
        if name is None:
            return
        target = (msg.name or "").strip()
        p = self._participant(target)
        if p is None or target == name:
            await self._send_error(
                ws, "Pick another participant to remove."
            )
            return
        if p.is_scrum_master:
            await self._send_error(
                ws, "Delegate the Scrum Master role first."
            )
            return
        # the kicked identity must re-queue like a stranger — leaving
        # its uid in _known_uids would let it rejoin without approval
        if p.uid:
            self._known_uids.discard(p.uid)
        sockets = [s for s, n in self._connections.items() if n == target]
        for s in sockets:
            self._connections.pop(s, None)
            try:
                await s.close(code=4403)
            except Exception:
                pass
        if self.state.delegate_offer == target:
            self.state.delegate_offer = None
        await self._leave(
            target, f"{target} was removed by the Scrum Master."
        )

    async def _end_session(self, ws: WebSocket, msg: ClientMessage) -> None:
        """SM ends the session for everyone — the wrap-up screen gets
        the full attendance roster, then every socket closes 4405 so
        clients land on the celebration instead of a dead link."""
        name = await self._require_sm(ws, "end the session")
        if name is None:
            return
        self._ended = True
        await self._broadcast(
            ServerMessage(
                event="session_ended",
                message=await self._farewell(name, msg.text),
                names=sorted(self._attendance),
                state=self.state,
            )
        )
        # wrap-up comments post AFTER the room closes — N Jira writes
        # must not hold the wrap-up screen hostage behind HTTP latency
        if msg.post_jira:
            committed = [
                r for r in self._rounds.values() if r.state.committed
            ]
            if committed:
                self._spawn(self._post_wrapup(committed, name))
        for sock in list(self._connections):
            try:
                await sock.close(code=4405)
            except Exception:
                pass
        # close() still fires disconnect() per socket — clear first so
        # nobody "leaves" a finished session and pings the facilitator
        self._connections.clear()
        # a finished session must not resurrect on the next boot
        persist.drop(self.state.session_id)

    async def _post_wrapup(self, rounds: list, sm_name: str) -> None:
        """One wrap-up comment per committed ticket — the audit trail
        lives on the ticket in Jira. Best-effort per ticket: a failed
        write can't cancel the rest or break the already-ended room."""
        for rnd in rounds:
            body = _wrapup_comment(self.state.session_id, sm_name, rnd)
            try:
                await asyncio.to_thread(
                    self._store.add_comment, rnd.ticket.key, body
                )
            except Exception:
                log.exception(
                    "wrap-up comment failed for %s", rnd.ticket.key
                )

    def _session_facts(self, sm_name: str, sm_note: str | None) -> dict:
        """What the session actually did — grounds both the LLM
        farewell and the fallback line."""
        # a committed round only flips closed when the SM moves on —
        # sessions that end right after a commit still count it
        committed = [r for r in self._rounds.values() if r.state.committed]
        covered = [
            r
            for r in self._rounds.values()
            if r.state.closed or r.state.committed
        ]
        return {
            "ended_by": sm_name,
            "sm_note": (sm_note or "").strip()[:MAX_TEXT_LEN] or None,
            "participants": len(self._attendance),
            "tickets_covered": len(covered),
            "estimates_committed": len(committed),
            "story_points": sum(
                r.state.proposed_points or 0 for r in committed
            ),
            "votes_cast": sum(
                len(r.state.votes) for r in self._rounds.values()
            ),
        }

    @staticmethod
    def _farewell_fallback(facts: dict) -> str:
        """Honest send-off when the model can't write one — the line
        reflects what the session actually did, not canned confetti.
        sm_note is LLM-only input — never quoted back verbatim."""
        if facts["estimates_committed"]:
            return (
                f"{facts['tickets_covered']} ticket(s) covered, "
                f"{facts['story_points']} SP committed — "
                "great estimating, team!"
            )
        if facts["participants"] <= 1:
            return "Room opened and wrapped — invite the team next time!"
        if not facts["tickets_covered"]:
            return "The team gathered, but no tickets were estimated."
        return "Tickets discussed, nothing committed — close one out next time."

    async def _farewell(self, sm_name: str, sm_note: str | None) -> str:
        """The facilitator's sign-off — LLM writes it when it can,
        bounded so a slow model can't stall the room closing."""
        facts = self._session_facts(sm_name, sm_note)
        try:
            text = await asyncio.wait_for(
                asyncio.to_thread(generate_session_farewell, facts),
                timeout=8,
            )
        except Exception:
            text = None
        return text or self._farewell_fallback(facts)

    async def _pick(self, ws: WebSocket, msg: ClientMessage) -> None:
        name = await self._require_sm(ws, "pick the ticket")
        if name is None:
            return
        key = (msg.key or "").strip()
        target = self._rounds.get(key)
        if target and target.state.closed:
            if target.state.committed:
                # committed = estimate already written to Jira — terminal
                await self._send_error(
                    ws,
                    f"Round on {key} is done — "
                    f"{target.state.proposed_points} SP committed.",
                )
                return
            target.state.closed = False  # reopen an unfinished round
        active = self._round()
        if active is not None:
            if active is target:
                return  # already the active round
            if active.state.committed:
                # committed rounds auto-close when you move on
                active.state.closed = True
            # unfinished rounds stay open — paused, resume on re-pick
        if target is None:
            ticket = next(
                (t for t in self.state.tickets if t.key == key), None
            ) or await asyncio.to_thread(self._store.get_ticket, key)
            if ticket is None:
                await self._send_error(ws, f"Ticket {key} not found.")
                return
            target = Round(ticket, self._store, self)
            target.state.idle_review_sec = _env_float(
                "IDLE_REVIEW_SEC", 45.0
            )
            self._rounds[key] = target
            self.state.rounds[key] = target.state
        self.state.active_ticket = key
        await self.push_state()
        self._say_later(
            target,
            # a round with a log is being resumed — recap, don't re-present
            "The Scrum Master switched back to this ticket — recap "
            "where the round stands in one line."
            if target.state.agent_log
            else f"The Scrum Master opened {key} for discussion. "
            "Present the ticket and invite the team to discuss it — "
            "voting starts later, when the Scrum Master is ready.",
        )

    async def _close(self, ws: WebSocket, msg: ClientMessage) -> None:
        name = await self._require_sm(ws, "close rounds")
        if name is None:
            return
        rnd = self._round()
        if rnd is None:
            return
        # close FIRST — the facilitator's wrap-up is pure narration and
        # must not hold the state change hostage behind model latency
        rnd.state.closed = True
        rnd.state.analyzing = False  # a thinking cue on a dead round lies
        # same for a timebox chip on a dead round — the sleeper exits
        # on its staleness check instead of churning till expiry
        rnd.state.timer_ends_at = None
        self._armed_timers.pop(rnd.ticket.key, None)
        self.state.active_ticket = None
        await self.push_state()
        self._say_later(
            rnd,
            "The Scrum Master is closing this round — wrap it up in "
            "one line.",
        )

    # ---------- round-level actions ----------

    async def _vote(self, ws: WebSocket, msg: ClientMessage) -> None:
        rnd = self._round()
        if rnd is None or rnd.state.phase != SessionPhase.VOTING:
            await self._send_error(ws, "Voting is not open.")
            return
        name = self._connections.get(ws, "")
        if not name:
            await self._send_error(ws, "Join first, then vote.")
            return
        if msg.value not in FIBONACCI_DECK:
            await self._send_error(
                ws,
                "Invalid value — pick a Fibonacci card: "
                + ", ".join(str(v) for v in FIBONACCI_DECK)
                + ".",
            )
            return
        if self._is_sm(name):
            await self._send_error(
                ws,
                "Scrum Masters facilitate — the team votes, "
                "you approve the final estimate.",
            )
            return
        rnd.state.votes[name] = msg.value
        voters = [
            p.name
            for p in self.state.participants
            if not p.is_scrum_master
        ]
        pending = [n for n in voters if n not in rnd.state.votes]
        if pending:
            # generic ack — the agent only wakes once voting is complete
            await rnd.push_agent(
                f"{name} voted. Waiting on: {', '.join(pending)}."
            )
            return
        # all votes in -> reveal deterministically (mechanical, nothing
        # for the model to decide), then let it analyze REAL values —
        # without them it narrates a fabricated spread and fake voters
        rnd.state.phase = SessionPhase.REVEALED
        rnd.state.analyzing = True  # thinking cue rides the reveal push
        await self.push_state()
        self._spawn(self._analyze_votes(rnd))

    async def _analyze_votes(self, rnd: "Round") -> None:
        """Full-deck analysis — the reveal already broadcast; the
        facilitator's read on the spread lands when it lands. Off the
        meeting lock so a slow model can't stall the room."""
        try:
            result = await self._locked_turn(
                rnd,
                f"All votes are in: {_vote_summary(rnd)}. Analyze the "
                "spread — call start_discussion if it needs talking "
                "through, or propose an estimate.",
            )
            if (
                rnd.state.phase != SessionPhase.REVEALED
                or rnd.state.closed
                or self._ended
            ):
                # a revote/adjust/close slipped in — stale tool calls
                # mustn't resurrect a wiped proposal or move the
                # phase back (close leaves phase untouched, so it
                # can't be caught by the phase check alone)
                return
            rnd.state.analyzing = False  # rides the agent broadcast
            rnd._apply_result(result)
            await rnd.push_agent(result["discussion"])
        except Exception:
            log.exception("vote analysis turn failed")
        finally:
            # any exit that left the flag up (guard, error, empty
            # narration) still owes the room a clear
            if rnd.state.analyzing:
                rnd.state.analyzing = False
                await self.push_state()

    async def _approve(self, ws: WebSocket, msg: ClientMessage) -> None:
        name = self._connections.get(ws, "")
        rnd = self._round()
        if rnd is None or rnd.state.phase != SessionPhase.PROPOSED:
            return
        if not self._is_sm(name):
            await self._send_error(
                ws, "Only the Scrum Master can approve."
            )
            return
        pts = rnd.state.proposed_points
        await rnd.push_agent(f"Committing {rnd.ticket.key} at {pts} SP…")
        self._spawn(
            self._commit_later(
                rnd,
                f"Scrum Master {name} approved your estimate of {pts} "
                "story points. Commit it to the ticket with "
                f"commit_estimate.{_commit_comment_note(msg.text)}",
            )
        )

    async def _commit_later(self, rnd: "Round", prompt: str) -> None:
        """Approval/adjust commit — catch field edits that arrived after
        the proposal first, then the commit_estimate tool call lands
        when it lands; a revote/close that slipped in cancels it."""
        try:
            await self._extract_changes(rnd)
            result = await self._locked_turn(rnd, prompt)
            if (
                rnd.state.phase != SessionPhase.PROPOSED
                or rnd.state.closed
                or self._ended
            ):
                # a revote wiped the proposal mid-turn, or the SM
                # closed the round — nothing to commit; a dropped
                # write is recoverable via reopen, a wrong Jira
                # write isn't
                return
            committed = rnd._apply_result(result)
            if committed:
                # a committed round is done — drop any timebox still
                # ticking so the chip doesn't count down on a finished
                # card; the sleeper exits on its staleness check
                rnd.state.timer_ends_at = None
                self._armed_timers.pop(rnd.ticket.key, None)
                await self._broadcast(
                    ServerMessage(
                        event="committed",
                        message=(
                            f"{rnd.ticket.key} estimated at "
                            f"{rnd.state.proposed_points} SP"
                        ),
                        state=self.state,
                    )
                )
            await rnd.push_agent(result["discussion"])
        except Exception:
            log.exception("commit turn failed")

    async def _adjust(self, ws: WebSocket, msg: ClientMessage) -> None:
        name = self._connections.get(ws, "")
        rnd = self._round()
        if rnd is None or rnd.state.phase != SessionPhase.PROPOSED:
            return
        if not self._is_sm(name):
            await self._send_error(
                ws, "Only the Scrum Master can adjust."
            )
            return
        if msg.value not in FIBONACCI_DECK:
            await self._send_error(
                ws, "Adjusted estimate must be a Fibonacci value."
            )
            return
        await rnd.push_agent(
            f"Committing {rnd.ticket.key} at {msg.value} SP…"
        )
        self._spawn(
            self._commit_later(
                rnd,
                f"Scrum Master {name} adjusted the estimate to "
                f"{msg.value} story points. Commit it to the ticket "
                f"with commit_estimate.{_commit_comment_note(msg.text)}",
            )
        )

    async def _propose(self, ws: WebSocket, msg: ClientMessage) -> None:
        name = self._connections.get(ws, "")
        rnd = self._round()
        if rnd is None or rnd.state.phase not in (
            SessionPhase.DISCUSSION,
            SessionPhase.REVEALED,
        ):
            return
        if not self._is_sm(name):
            await self._send_error(
                ws, "Only the Scrum Master can request a proposal."
            )
            return
        await rnd.push_agent("Weighing the votes and the discussion…")
        self._spawn(self._propose_later(rnd))

    async def _propose_later(self, rnd: "Round") -> None:
        """Extraction first (field edits surface at the review moment),
        then the model's pick — both off the meeting lock so a slow
        model can't stall the room."""
        try:
            await self._extract_changes(rnd)
            result = await self._locked_turn(
                rnd,
                "The Scrum Master requests your proposal now. Weigh "
                "the votes and the discussion, then call propose.",
            )
            if rnd.state.phase not in (
                SessionPhase.DISCUSSION,
                SessionPhase.REVEALED,
            ) or rnd.state.closed or self._ended:
                # a revote/close slipped in mid-turn — don't resurrect
                # a proposal onto a wiped or closed deck
                return
            rnd._apply_result(result)
            await rnd.push_agent(result["discussion"])
        except Exception:
            log.exception("proposal turn failed")

    async def _estimate(self, ws: WebSocket, msg: ClientMessage) -> None:
        """REFINING → VOTING: discussion is done, open the cards."""
        name = self._connections.get(ws, "")
        rnd = self._round()
        if rnd is None or rnd.state.phase != SessionPhase.REFINING:
            return
        if not self._is_sm(name):
            await self._send_error(
                ws, "Only the Scrum Master starts the estimate."
            )
            return
        rnd.state.phase = SessionPhase.VOTING
        await self.push_state()
        self._say_later(
            rnd,
            "The Scrum Master opened voting — invite everyone to pick a "
            "card or type a number now.",
        )

    async def _revote(self, ws: WebSocket, msg: ClientMessage) -> None:
        """Votes revealed/queued but the spread didn't converge — wipe
        them and open the deck again on the same ticket. Allowed any
        time votes might exist (mid-vote reset counts too); REFINING
        has nothing to redo and COMMITTED already reached Jira."""
        name = self._connections.get(ws, "")
        rnd = self._round()
        if rnd is None or rnd.state.phase not in (
            SessionPhase.VOTING,
            SessionPhase.REVEALED,
            SessionPhase.DISCUSSION,
            SessionPhase.PROPOSED,
        ):
            return
        if not self._is_sm(name):
            await self._send_error(
                ws, "Only the Scrum Master calls a revote."
            )
            return
        rnd.state.votes = {}
        rnd.state.proposed_points = None
        rnd.state.proposed_comment = None
        rnd.state.analyzing = False  # any in-flight analysis is stale now
        rnd.state.phase = SessionPhase.VOTING
        await self.push_state()
        self._say_later(
            rnd,
            "The Scrum Master called a revote — every vote and your "
            "proposal are wiped. Ask the team to pick a card again; "
            "the spread didn't converge the first time.",
        )

    async def _timer(self, ws: WebSocket, msg: ClientMessage) -> None:
        """Arm (value=seconds) or clear (value=0) the round's timebox.
        The deadline rides the normal broadcast — clients count down
        locally; one sleeper task fires the nudge at expiry. Cheap:
        no LLM here, no per-second pushes."""
        name = self._connections.get(ws, "")
        rnd = self._round()
        if (
            rnd is None
            or rnd.state.closed
            or rnd.state.committed
            or self._ended
        ):
            return
        if not self._is_sm(name):
            await self._send_error(
                ws, "Only the Scrum Master sets the timer."
            )
            return
        # clamp: 0 clears, anything above an hour is a client bug —
        # a meeting timebox doesn't outlive the room
        secs = min(max(msg.value or 0, 0), 3600)
        rnd.state.timer_ends_at = (
            time.time() + secs if secs > 0 else None
        )
        await self.push_state()
        if rnd.state.timer_ends_at is not None:
            deadline = rnd.state.timer_ends_at
            self._armed_timers[rnd.ticket.key] = deadline
            self._spawn(self._timer_later(rnd, deadline))

    async def _timer_later(self, rnd: "Round", deadline: float) -> None:
        """Sleep until the timebox ends, then fire ONE facilitator
        nudge — off the meeting lock. A re-arm, clear, close, commit,
        or park while asleep cancels it; stale timers never speak."""
        try:
            await asyncio.sleep(max(0, deadline - time.time()))
            if rnd.state.timer_ends_at != deadline:
                return  # re-armed or cleared while we slept
            if self._armed_timers.get(rnd.ticket.key) == deadline:
                # pop only our own entry — a re-arm already replaced it
                self._armed_timers.pop(rnd.ticket.key, None)
            rnd.state.timer_ends_at = None
            await self.push_state()  # timer chip drops from every screen
            if (
                rnd.state.closed
                or rnd.state.committed
                or self._ended
                or self._round() is not rnd
            ):
                return  # the round moved on — no nudge needed
            result = await self._locked_turn(
                rnd,
                f"The timebox expired during {rnd.state.phase.value}. "
                "Nudge the team toward the next step in one line.",
            )
            if (
                rnd.state.closed
                or rnd.state.committed
                or self._ended
                or self._round() is not rnd
                or rnd.state.timer_ends_at is not None
            ):
                # a re-arm/close/commit landed mid-turn — swallowing
                # the nudge beats a stale "time's up" mid-new-timebox
                return
            await rnd.push_agent(result["discussion"])
        except Exception:
            log.exception("round timer failed")

    def _resume_timers(self) -> None:
        """Re-arm timer sleepers after a restore — snapshots carry the
        deadline but the task died with the last process. Expired
        deadlines just clear: a 'time's up' hours late is noise."""
        if self._ended:
            return
        now = time.time()
        for key, rnd in self._rounds.items():
            ends = rnd.state.timer_ends_at
            if ends is None:
                continue
            if ends <= now:
                rnd.state.timer_ends_at = None
                continue
            if self._armed_timers.get(key) != ends:
                self._armed_timers[key] = ends
                self._spawn(self._timer_later(rnd, ends))

    async def _review(self, ws: WebSocket, msg: ClientMessage) -> None:
        """SM asks for the field-edit extraction over the collected
        discussion — answers the 'are we done talking?' question."""
        name = self._connections.get(ws, "")
        rnd = self._round()
        if rnd is None or rnd.state.closed:
            # the modal is sitting on an "analyzing" spinner waiting
            # for `reviewed` — a silent return strands it forever
            await self._send_error(ws, "No open round to review.")
            return
        if not self._is_sm(name):
            await self._send_error(
                ws, "Only the Scrum Master reviews changes."
            )
            return
        # extraction is a model pass — off the lock; the modal spins
        # on `reviewed` anyway, so async delivery is the same UX
        self._spawn(self._review_later(ws, rnd))

    async def _review_later(self, ws: WebSocket, rnd: "Round") -> None:
        try:
            before = len(self.state.proposed_changes)
            await self._extract_changes(rnd)
            await ws.send_text(
                ServerMessage(
                    event="reviewed",
                    message=str(
                        len(self.state.proposed_changes) - before
                    ),
                    state=self.state,
                ).model_dump_json()
            )
        except Exception:
            log.exception("review task failed")

    async def _submit_changes(self, ws: WebSocket, msg: ClientMessage) -> None:
        """SM submits the reviewed field edits in one shot — the agent
        polishes each kept value once, then all writes land in Jira."""
        name = await self._require_sm(ws, "submit changes")
        if name is None:
            return
        queue = {c.id: c for c in self.state.proposed_changes}
        dropped_keys: list[str] = []
        for cid in set(msg.dropped or []):
            ch = queue.pop(cid, None)
            if ch is not None:
                self._settled_changes.add((ch.ticket_key, ch.field))
                dropped_keys.append(ch.ticket_key)
        kept: dict[str, TicketChange] = {}
        for cid, value in (msg.values or {}).items():
            ch = queue.pop(cid, None)
            if ch is None:
                continue
            edited = (value or "").strip()
            if len(edited) > MAX_TEXT_LEN:
                await self._send_error(
                    ws, f"A field value exceeds {MAX_TEXT_LEN} "
                    "characters — trim it and submit again."
                )
                return
            if edited:
                ch = ch.model_copy(update={"value": edited})
            kept[cid] = ch
        if not kept and not dropped_keys:
            return
        # pop the decided cards + mark settled NOW, atomically under the
        # lock — a second submit or a fresh extraction queuing behind the
        # writes must never re-grab them (settled covers failed writes
        # too — same as before; the SM's decision stands)
        for ch in kept.values():
            self._settled_changes.add((ch.ticket_key, ch.field))
        self.state.proposed_changes = [
            c for c in self.state.proposed_changes if c.id in queue
        ]
        # the polish pass + Jira writes are slow IO — they run off the
        # lock; `changes_applied` reaches the modal when they land
        self._spawn(
            self._submit_later(ws, name, kept, dropped_keys)
        )

    async def _submit_later(
        self,
        ws: WebSocket,
        name: str,
        kept: dict[str, "TicketChange"],
        dropped_keys: list[str],
    ) -> None:
        """Polish + Jira writes + result events — everything the SM's
        Submit waits on, minus the lock it used to hold the room on."""
        try:
            applied, failed = [], []
            if kept:
                # polish all kept values for a ticket in ONE pass — the
                # SM's wording gets cleaned without paying a call per field
                by_ticket: dict[str, dict[str, str]] = {}
                for ch in kept.values():
                    by_ticket.setdefault(ch.ticket_key, {})[
                        ch.field
                    ] = ch.value
                polished: dict[str, dict[str, str]] = {}
                # polish is an LLM call — serialize it with every other
                # model call so a submit can't overlap a facilitator
                # turn and double the box's load
                async with self._agent_lock:
                    for key, values in by_ticket.items():
                        try:
                            polished[key] = await asyncio.to_thread(
                                polish_field_updates, key, values
                            )
                        except Exception:
                            polished[key] = values  # never block on a cleanup
                for ch in kept.values():
                    final = polished.get(ch.ticket_key, {}).get(
                        ch.field, ch.value
                    )
                    ok = await asyncio.to_thread(
                        self._store.update_field,
                        ch.ticket_key,
                        ch.field,
                        final,
                    )
                    (applied if ok else failed).append(ch.field)
                    if ok:
                        for t in (
                            [
                                t
                                for t in self.state.tickets
                                if t.key == ch.ticket_key
                            ]
                            + [
                                r.ticket
                                for r in self._rounds.values()
                                if r.ticket.key == ch.ticket_key
                            ]
                        ):
                            _apply_field_to_ticket(t, ch.field, final)
            keys = sorted(
                {ch.ticket_key for ch in kept.values()} | set(dropped_keys)
            )
            key = ", ".join(keys)
            parts = []
            if applied:
                parts.append(f"updated {', '.join(applied)}")
            if dropped_keys:
                parts.append(f"{len(dropped_keys)} rejected")
            if failed:
                parts.append(f"couldn't write {', '.join(failed)}")
            await self._line(
                f"{name} submitted field edits — "
                f"{'; '.join(parts)} on {key}."
            )
            if applied and not failed:
                result = f"Updated {len(applied)} field(s) on {key}."
            elif applied:
                result = (
                    f"{len(applied)} updated, {len(failed)} failed "
                    f"on {key}."
                )
            elif failed:
                result = f"Could not write {', '.join(failed)} on {key}."
            else:
                result = (
                    f"Rejected {len(dropped_keys)} change(s) on {key}."
                )
            try:
                await ws.send_text(
                    ServerMessage(
                        event="changes_applied",
                        message=result,
                        state=self.state,
                    ).model_dump_json()
                )
            except Exception:
                pass  # the submitter's socket died mid-write — the
                # writes already landed; nothing to report to
            await self.push_state()
        except Exception:
            log.exception("submit_changes task failed")

    async def _chat(self, ws: WebSocket, msg: ClientMessage) -> None:
        name = self._connections.get(ws, "")
        if not name:
            await self._send_error(
                ws, "Join first — then you can chat."
            )
            return
        question = (msg.text or "").strip()
        if not question:
            return
        if len(question) > MAX_TEXT_LEN:
            await self._send_error(
                ws, f"Message too long — keep it under "
                f"{MAX_TEXT_LEN} characters."
            )
            return
        rnd = self._round()
        # a private ask (pm flag or "/pm ..." prefix) routes to that
        # person's own 1:1 memory — structurally invisible to everyone
        # else; never enters any shared log or agent history. Checked
        # BEFORE the vote shortcut: a private "8" is a question, not a vote
        private = msg.pm or question.lower().startswith("/pm ")
        if private:
            # private memory is keyed by identity — `name` was already
            # verified above, so anonymous sockets can't reach this
            if question.lower().startswith("/pm "):
                question = question[4:].strip()
            if question:
                await self._pm(name, question)
            return
        # a bare number typed while voting is open is a vote, not chat —
        # route it through _vote so all guards (SM, Fibonacci) apply
        if (
            rnd is not None
            and rnd.state.phase == SessionPhase.VOTING
            and question.isdigit()
        ):
            await self._vote(
                ws, ClientMessage(action="vote", value=int(question))
            )
            return
        # the agent decides via add_note whether this is substantive
        # reasoning worth capturing for its proposal; the explicit tag
        # stops the model from mistaking chat numbers for votes.
        # Batched via debounce — rapid chat flushes as ONE agent turn.
        # No round open -> the meeting's own facilitator answers
        # ("what can I do here?") instead of silently logging.
        if rnd is not None:
            # the "ready for review" idle cue resets on every line
            rnd.state.last_chat_at = time.time()
        self._chat_pending.append((name, question))
        self._chat_gen += 1
        self._spawn(self._flush_chat(self._chat_gen))

    async def _pm(self, name: str, question: str) -> None:
        """Private 1:1 ask — routed to that person's own memory. The
        whisper delivery is bound to THEIR socket by construction: even
        if the model calls whisper(to=someone-else), it can only reach
        the asker. Nothing lands in any shared log."""
        mem = self._private.get(name)
        if mem is None:
            mem = _AgentMemory(
                None,
                self._store,
                # bound delivery — this memory can only whisper its owner
                lambda _to, t: self._whisper(name, t),
            )
            self._private[name] = mem
        # private asks may inspect the live ticket via tools
        rnd = self._round()
        mem._agent["ticket"] = rnd.ticket if rnd is not None else None
        try:
            result = await mem.turn(
                # same ground-truth snapshot as the lobby — keeps the
                # private agent from confabulating session state
                f"{self._snapshot()}\n"
                + (
                    self._pending_changes_text(rnd.ticket.key)
                    if rnd is not None
                    else ""
                )
                + f"{name} asks privately: {question}",
                participants=self.state.participants,
                phase="private",
            )
        except Exception:
            log.exception("private facilitator turn failed")
            await self._whisper(
                name, "The facilitator hit an error — check the backend log."
            )
            return
        reply = result.get("discussion")
        if reply:
            await self._whisper(name, f"**You asked:** {question}\n\n{reply}")

    async def _flush_chat(self, gen: int) -> None:
        """Debounce window: wait, then batch every queued chat into a
        single agent turn. A newer message bumps _chat_gen — superseded
        flushes exit here, and the lock serializes with normal events."""
        await asyncio.sleep(_chat_debounce())
        async with self._lock:
            if gen != self._chat_gen or not self._chat_pending:
                return
            rnd = self._round()
            batch, self._chat_pending = self._chat_pending, []
            if rnd is not None:
                # collect raw chat for the field-edit extractor — it
                # reads the whole discussion at the review moment
                rnd._chat_log.extend(f"{n}: {q}" for n, q in batch)
                rnd._chat_log = rnd._chat_log[-300:]
            event = "\n".join(
                f"[chat — opinion, not a vote] {n}: {q}"
                for n, q in batch
            )
            questions = "\n".join(
                f"**{n} asked:** {q}" for n, q in batch
            )
            # the human's line broadcasts NOW — it must not wait behind
            # the model; the reply lands as its own line when ready
            if rnd is not None:
                await rnd.push_agent(questions)
            else:
                await self._line(questions)
        # the model turn runs WITHOUT the meeting lock — votes, joins
        # and other handlers must not queue behind a slow reply; agent
        # turns still serialize among themselves via _agent_lock
        try:
            result = await self._locked_turn(
                rnd if rnd is not None else self, event
            )
        except Exception:
            log.exception("chat flush agent turn failed")
            await self._broadcast(
                ServerMessage(
                    event="error",
                    message="The facilitator hit an error — "
                    "check the backend log.",
                )
            )
            return
        reply = result.get("discussion")
        if reply:
            if rnd is not None:
                await rnd.push_agent(reply)
            else:
                await self._line(reply)


class RoomManager:
    """Creates/tracks sessions; one per estimation meeting."""

    def __init__(self, store: JiraClient):
        self._store = store
        self._rooms: dict[str, Meeting] = {}

    def create(self) -> Optional[Meeting]:
        self._evict_idle()
        # global room ceiling — per-IP buckets only stop ONE loud
        # source; a botnet with N IPs gets N buckets, so the room
        # count itself needs a hard bound (<=0 disables)
        cap = int(_env_float("MAX_ROOMS", 200))
        if cap > 0 and len(self._rooms) >= cap:
            return None
        session_id = secrets.token_urlsafe(9)
        room = Meeting(session_id, self._store)
        self._rooms[session_id] = room
        return room

    def get(self, session_id: str) -> Optional[Meeting]:
        return self._rooms.get(session_id)

    def sockets_full(self) -> bool:
        """Global socket ceiling — same distributed-flood hole as the
        room cap: per-socket buckets police messages, not how many
        connections the process holds open (<=0 disables)."""
        cap = int(_env_float("MAX_TOTAL_SOCKETS", 1000))
        return cap > 0 and self.total_sockets() >= cap

    def total_sockets(self) -> int:
        # list() — create()/evict mutate _rooms from the HTTP
        # threadpool while this iterates on the event loop
        return sum(len(r._connections) for r in list(self._rooms.values()))

    def load(self) -> None:
        """Rehydrate snapshots back into live rooms on boot. Sockets
        and agent memory come back empty — participants rejoin (their
        uids still skip the approval queue), the facilitator re-reads
        state; everything else resumes exactly where it stopped."""
        ttl = _env_float("ROOM_TTL_HOURS", 24) * 3600
        now = time.time()
        for sid, snap in persist.read_all():
            try:
                # past-TTL rooms would evict on first create anyway —
                # skip loading them and drop the stale file now
                if now - snap.get("last_active", 0) > ttl:
                    persist.drop(sid)
                    continue
                room = Meeting(sid, self._store)
                room.state = SessionState.model_validate(snap["state"])
                # pending joiners' sockets died with the last process —
                # they'll re-knock, no stale queue
                room.state.pending = []
                uids = snap.get("participant_uids") or {}
                for p in room.state.participants:
                    p.uid = uids.get(p.name)
                room._known_uids = set(snap.get("known_uids") or [])
                room._attendance = set(snap.get("attendance") or [])
                room._settled_changes = {
                    tuple(x) for x in snap.get("settled") or []
                }
                room._last_active = snap.get("last_active", now)
                round_tickets = snap.get("round_tickets") or {}
                for key, rstate in room.state.rounds.items():
                    # a snapshot mid-analysis would boot showing a
                    # thinking cue forever — no task resumes the turn
                    rstate.analyzing = False
                    tdata = round_tickets.get(key)
                    ticket = (
                        Ticket.model_validate(tdata)
                        if tdata
                        else next(
                            (
                                t
                                for t in room.state.tickets
                                if t.key == key
                            ),
                            None,
                        )
                    )
                    if ticket is None:
                        log.warning(
                            "persist: %s round %s has no ticket — dropped",
                            sid,
                            key,
                        )
                        room.state.rounds.pop(key, None)
                        continue
                    rnd = Round(ticket, self._store, room)
                    # state.rounds[key] is already this RoundState —
                    # assigning keeps the live alias (_rounds mutates
                    # state.rounds, broadcasts read state.rounds)
                    rnd.state = rstate
                    room._rounds[key] = rnd
                self._rooms[sid] = room
            except Exception:
                log.exception(
                    "persist: failed to restore session %s", sid
                )
        if self._rooms:
            log.info("persist: restored %d session(s)", len(self._rooms))

    def _evict_idle(self) -> None:
        """Drop rooms with nobody connected past ROOM_TTL_HOURS —
        sessions live in memory, so a hosted instance would otherwise
        accumulate every room ever created."""
        ttl = _env_float("ROOM_TTL_HOURS", 24) * 3600
        now = time.time()
        for sid, room in list(self._rooms.items()):
            if not room._connections and now - room._last_active > ttl:
                self._rooms.pop(sid, None)
                persist.drop(sid)
