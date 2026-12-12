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
import os
import re
import time
import uuid
from typing import Optional

from fastapi import WebSocket

from langchain_core.messages import HumanMessage

from app.agent import agent_step
from app.agent.graph import (
    AgentState,
    extract_ticket_changes,
    polish_field_updates,
)
from app.jira import JiraClient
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
        self._agent["reveal_votes"] = False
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
        self._chat_pending: list[tuple[str, str]] = []
        self._chat_gen = 0  # debounce generation — superseded flushes exit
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

    async def _agent_turn(self, text: str) -> dict:
        return await self._mem.turn(
            f"{self._snapshot()}\n{text}",
            participants=self.state.participants,
            phase="meeting",
        )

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
        chat arrived since the last pass."""
        if len(rnd._chat_log) == rnd._chat_extracted:
            return
        try:
            changes = await asyncio.to_thread(
                extract_ticket_changes, rnd._chat_log, rnd.ticket
            )
        except Exception:
            import traceback

            traceback.print_exc()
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
        dead: list[WebSocket] = []
        for ws in self._connections:
            try:
                await ws.send_text(msg.model_dump_json())
            except Exception:
                dead.append(ws)
        for ws in dead:
            self._connections.pop(ws, None)

    async def push_state(self) -> None:
        await self._broadcast(
            ServerMessage(event="state", state=self.state)
        )

    async def _line(self, text: str) -> None:
        """Session-level log line (joins, picks, closes) — deterministic,
        no LLM. The facilitator only speaks inside rounds."""
        self.state.agent_log.append(text)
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
        self._connections[ws] = ""
        await ws.send_text(
            ServerMessage(event="state", state=self.state).model_dump_json()
        )

    async def disconnect(self, ws: WebSocket) -> None:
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
                    await self.push_state()
                    event += (
                        f" All votes are in: {_vote_summary(rnd)}. "
                        "Analyze the spread — start_discussion if it "
                        "needs talking through, or propose an estimate."
                    )
            result = await rnd._agent_turn(event)
            if result.get("reveal_votes"):
                rnd.state.phase = SessionPhase.REVEALED
            rnd._apply_result(result)
            await rnd.push_agent(result["discussion"])
        else:
            await self._line(event)

    # ---------- client actions ----------

    async def handle(self, ws: WebSocket, msg: ClientMessage) -> None:
        async with self._lock:
            handler = {
                "join": self._join,
                "search": self._search,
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
                "approve_join": self._approve_join,
                "deny_join": self._deny_join,
                "approve_change": self._approve_change,
                "reject_change": self._reject_change,
                "estimate": self._estimate,
                "review": self._review,
                "submit_changes": self._submit_changes,
            }.get(msg.action)
            if handler is None:
                await ws.send_text(
                    ServerMessage(
                        event="error", message=f"Unknown action: {msg.action}"
                    ).model_dump_json()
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
            await ws.send_text(
                ServerMessage(
                    event="error", message="Join requires a name."
                ).model_dump_json()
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
    ) -> None:
        """Add a joiner to the roster — used by direct joins (creator,
        leaderless sessions) and SM-approved pending requests."""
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
            # mid-round join — the round's facilitator greets in context
            result = await rnd._agent_turn(f"{joined_as}.")
            await rnd.push_agent(result["discussion"])
        else:
            await self._line(f"{joined_as}.")

    async def _approve_join(
        self, ws: WebSocket, msg: ClientMessage
    ) -> None:
        name = self._connections.get(ws, "")
        if not self._is_sm(name):
            await ws.send_text(
                ServerMessage(
                    event="error",
                    message="Only the Scrum Master admits joiners.",
                ).model_dump_json()
            )
            return
        target = (msg.name or "").strip()
        sock, req = next(
            ((s, r) for s, r in self._pending.items() if r[0] == target),
            (None, None),
        )
        if sock is None or req is None:
            await ws.send_text(
                ServerMessage(
                    event="error", message=f"No pending join for {target}."
                ).model_dump_json()
            )
            return
        self._pending.pop(sock)
        self.state.pending = [r[0] for r in self._pending.values()]
        await self._admit(sock, req[0], req[1], req[2])

    async def _deny_join(
        self, ws: WebSocket, msg: ClientMessage
    ) -> None:
        name = self._connections.get(ws, "")
        if not self._is_sm(name):
            await ws.send_text(
                ServerMessage(
                    event="error",
                    message="Only the Scrum Master admits joiners.",
                ).model_dump_json()
            )
            return
        target = (msg.name or "").strip()
        sock = next(
            (s for s, r in self._pending.items() if r[0] == target), None
        )
        if sock is None:
            await ws.send_text(
                ServerMessage(
                    event="error", message=f"No pending join for {target}."
                ).model_dump_json()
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
        name = self._connections.get(ws, "")
        if not self._is_sm(name):
            await ws.send_text(
                ServerMessage(
                    event="error",
                    message="Only the Scrum Master approves changes.",
                ).model_dump_json()
            )
            return
        ch = self._find_change((msg.key or "").strip())
        if ch is None:
            await ws.send_text(
                ServerMessage(
                    event="error", message="No such proposed change."
                ).model_dump_json()
            )
            return
        self.state.proposed_changes = [
            c for c in self.state.proposed_changes if c.id != ch.id
        ]
        self._settled_changes.add((ch.ticket_key, ch.field))
        # msg.text = the SM's edited value from the review modal —
        # the reviewed text is what gets written, not the agent's draft
        value = (msg.text or "").strip() or ch.value
        ok = await asyncio.to_thread(
            self._store.update_field, ch.ticket_key, ch.field, value
        )
        if ok:
            # keep in-memory tickets in sync — otherwise the agent reads
            # the stale field and proposes the same change again, and the
            # peek view shows outdated data
            for t in (
                [t for t in self.state.tickets if t.key == ch.ticket_key]
                + [
                    r.ticket
                    for r in self._rounds.values()
                    if r.ticket.key == ch.ticket_key
                ]
            ):
                if ch.field == "labels":
                    t.labels = sorted(
                        set(
                            t.labels
                            + [
                                s.strip()
                                for s in value.split(",")
                                if s.strip()
                            ]
                        )
                    )
                else:
                    setattr(t, ch.field, value)
            await self._line(
                f"{name} applied the {ch.field} update on {ch.ticket_key}."
            )
        else:
            await self._line(
                f"Could not write {ch.field} to {ch.ticket_key} in Jira."
            )
        await self.push_state()

    async def _reject_change(self, ws: WebSocket, msg: ClientMessage) -> None:
        """SM rejects a proposed ticket edit — drops it, no Jira write."""
        name = self._connections.get(ws, "")
        if not self._is_sm(name):
            await ws.send_text(
                ServerMessage(
                    event="error",
                    message="Only the Scrum Master rejects changes.",
                ).model_dump_json()
            )
            return
        ch = self._find_change((msg.key or "").strip())
        if ch is None:
            await ws.send_text(
                ServerMessage(
                    event="error", message="No such proposed change."
                ).model_dump_json()
            )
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
        name = self._connections.get(ws, "")
        if not self._is_sm(name):
            await ws.send_text(
                ServerMessage(
                    event="error",
                    message="Only the Scrum Master searches tickets.",
                ).model_dump_json()
            )
            return
        text = (msg.text or "").strip()
        if not text:
            if msg.ask:
                return
            jql: str | None = None  # empty -> the configured default JQL
        elif msg.ask:
            from app.jira.nl_query import to_jql

            try:
                statuses = await asyncio.to_thread(self._store.list_statuses)
            except Exception:
                statuses = []
            def _check(j: str) -> str | None:
                try:
                    self._store.list_tickets(j)
                    return None
                except Exception as e:
                    return str(e)

            try:
                # LLM translate + Jira fetch are blocking — thread them so
                # the event loop (all sessions, pings, broadcasts) stays
                # alive while Ollama queues behind an in-flight turn.
                # validate= gives the model one self-correction on bad JQL
                jql = await asyncio.to_thread(
                    to_jql, text, statuses=statuses, validate=_check
                )
            except RuntimeError as e:
                await ws.send_text(
                    ServerMessage(
                        event="error", message=str(e)
                    ).model_dump_json()
                )
                return
        else:
            jql = _to_jql(text)
        try:
            tickets = await asyncio.to_thread(self._store.list_tickets, jql)
        except Exception as e:
            await ws.send_text(
                ServerMessage(
                    event="error",
                    message=f"Ticket query failed ({jql}): {e}",
                ).model_dump_json()
            )
            return
        # searches ADD to the bucket (dedupe by key) — the SM builds the
        # session's agenda incrementally; remove/clear prune it
        have = {t.key for t in self.state.tickets}
        self.state.tickets.extend(t for t in tickets if t.key not in have)
        self.state.last_query = jql or "project backlog (default)"
        await self.push_state()

    async def _remove_ticket(self, ws: WebSocket, msg: ClientMessage) -> None:
        name = self._connections.get(ws, "")
        if not self._is_sm(name):
            await ws.send_text(
                ServerMessage(
                    event="error",
                    message="Only the Scrum Master prunes the bucket.",
                ).model_dump_json()
            )
            return
        key = (msg.key or "").strip()
        rnd = self._rounds.get(key)
        closed_open = False
        if rnd is not None and not rnd.state.closed:
            # removing a ticket mid-estimation = close the round first —
            # the record stays in the summary, so dropping it is one
            # action but never silent
            rnd.state.closed = True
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
        name = self._connections.get(ws, "")
        if not self._is_sm(name):
            await ws.send_text(
                ServerMessage(
                    event="error",
                    message="Only the Scrum Master clears the bucket.",
                ).model_dump_json()
            )
            return
        if any(not r.state.closed for r in self._rounds.values()):
            await ws.send_text(
                ServerMessage(
                    event="error",
                    message="A round is still open — close it first.",
                ).model_dump_json()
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
        name = self._connections.get(ws, "")
        if not self._is_sm(name):
            await ws.send_text(
                ServerMessage(
                    event="error",
                    message="Only the Scrum Master can delegate.",
                ).model_dump_json()
            )
            return
        target = (msg.name or "").strip()
        p = self._participant(target)
        if p is None or target == name:
            await ws.send_text(
                ServerMessage(
                    event="error",
                    message="Pick a joined participant to delegate to.",
                ).model_dump_json()
            )
            return
        if p.is_scrum_master:
            await ws.send_text(
                ServerMessage(
                    event="error",
                    message=f"{target} is already a Scrum Master.",
                ).model_dump_json()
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
            await ws.send_text(
                ServerMessage(
                    event="error",
                    message="No Scrum Master offer is waiting for you.",
                ).model_dump_json()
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
            await ws.send_text(
                ServerMessage(
                    event="error",
                    message="No Scrum Master offer is waiting for you.",
                ).model_dump_json()
            )
            return
        self.state.delegate_offer = None
        await self._line(f"{name} declined the Scrum Master role.")

    async def _claim_sm(self, ws: WebSocket, msg: ClientMessage) -> None:
        """Fallback for a leaderless session (SM left without delegating):
        any joined participant can take the role — only when nobody is SM."""
        name = self._connections.get(ws, "")
        if self._participant(name) is None:
            await ws.send_text(
                ServerMessage(
                    event="error", message="Join first, then claim."
                ).model_dump_json()
            )
            return
        if any(p.is_scrum_master for p in self.state.participants):
            await ws.send_text(
                ServerMessage(
                    event="error",
                    message="A Scrum Master is already in the session — "
                    "ask them to delegate.",
                ).model_dump_json()
            )
            return
        for p in self.state.participants:
            p.is_scrum_master = p.name == name
        await self._line(f"{name} took the Scrum Master role.")

    async def _kick(self, ws: WebSocket, msg: ClientMessage) -> None:
        """SM removes a participant — e.g. a stale duplicate from a dead
        tab. Their sockets close with 4403 so their client shows
        'removed' rather than silently reconnecting."""
        name = self._connections.get(ws, "")
        if not self._is_sm(name):
            await ws.send_text(
                ServerMessage(
                    event="error",
                    message="Only the Scrum Master removes participants.",
                ).model_dump_json()
            )
            return
        target = (msg.name or "").strip()
        p = self._participant(target)
        if p is None or target == name:
            await ws.send_text(
                ServerMessage(
                    event="error",
                    message="Pick another participant to remove.",
                ).model_dump_json()
            )
            return
        if p.is_scrum_master:
            await ws.send_text(
                ServerMessage(
                    event="error",
                    message="Delegate the Scrum Master role first.",
                ).model_dump_json()
            )
            return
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

    async def _pick(self, ws: WebSocket, msg: ClientMessage) -> None:
        name = self._connections.get(ws, "")
        if not self._is_sm(name):
            await ws.send_text(
                ServerMessage(
                    event="error",
                    message="Only the Scrum Master picks the ticket.",
                ).model_dump_json()
            )
            return
        key = (msg.key or "").strip()
        target = self._rounds.get(key)
        if target and target.state.closed:
            if target.state.committed:
                # committed = estimate already written to Jira — terminal
                await ws.send_text(
                    ServerMessage(
                        event="error",
                        message=(
                            f"Round on {key} is done — "
                            f"{target.state.proposed_points} SP committed."
                        ),
                    ).model_dump_json()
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
                await ws.send_text(
                    ServerMessage(
                        event="error",
                        message=f"Ticket {key} not found.",
                    ).model_dump_json()
                )
                return
            target = Round(ticket, self._store, self)
            target.state.idle_review_sec = _env_float(
                "IDLE_REVIEW_SEC", 45.0
            )
            self._rounds[key] = target
            self.state.rounds[key] = target.state
        self.state.active_ticket = key
        await self.push_state()
        result = await target._agent_turn(
            # a round with a log is being resumed — recap, don't re-present
            "The Scrum Master switched back to this ticket — recap "
            "where the round stands in one line."
            if target.state.agent_log
            else f"The Scrum Master opened {key} for discussion. "
            "Present the ticket and invite the team to discuss it — "
            "voting starts later, when the Scrum Master is ready."
        )
        await target.push_agent(result["discussion"])

    async def _close(self, ws: WebSocket, msg: ClientMessage) -> None:
        name = self._connections.get(ws, "")
        if not self._is_sm(name):
            await ws.send_text(
                ServerMessage(
                    event="error",
                    message="Only the Scrum Master closes rounds.",
                ).model_dump_json()
            )
            return
        rnd = self._round()
        if rnd is None:
            return
        result = await rnd._agent_turn(
            "The Scrum Master is closing this round — wrap it up in "
            "one line."
        )
        await rnd.push_agent(result["discussion"])
        rnd.state.closed = True
        self.state.active_ticket = None
        await self.push_state()

    # ---------- round-level actions ----------

    async def _vote(self, ws: WebSocket, msg: ClientMessage) -> None:
        rnd = self._round()
        if rnd is None or rnd.state.phase != SessionPhase.VOTING:
            await ws.send_text(
                ServerMessage(
                    event="error", message="Voting is not open."
                ).model_dump_json()
            )
            return
        name = self._connections.get(ws, "")
        if not name:
            await ws.send_text(
                ServerMessage(
                    event="error", message="Join first, then vote."
                ).model_dump_json()
            )
            return
        if msg.value not in FIBONACCI_DECK:
            await ws.send_text(
                ServerMessage(
                    event="error",
                    message=(
                        "Invalid value — pick a Fibonacci card: "
                        + ", ".join(str(v) for v in FIBONACCI_DECK)
                        + "."
                    ),
                ).model_dump_json()
            )
            return
        if self._is_sm(name):
            await ws.send_text(
                ServerMessage(
                    event="error",
                    message=(
                        "Scrum Masters facilitate — the team votes, "
                        "you approve the final estimate."
                    ),
                ).model_dump_json()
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
        await self.push_state()
        result = await rnd._agent_turn(
            f"All votes are in: {_vote_summary(rnd)}. Analyze the "
            "spread — call start_discussion if it needs talking "
            "through, or propose an estimate."
        )
        rnd._apply_result(result)
        await rnd.push_agent(result["discussion"])

    async def _approve(self, ws: WebSocket, msg: ClientMessage) -> None:
        name = self._connections.get(ws, "")
        rnd = self._round()
        if rnd is None or rnd.state.phase != SessionPhase.PROPOSED:
            return
        if not self._is_sm(name):
            await ws.send_text(
                ServerMessage(
                    event="error",
                    message="Only the Scrum Master can approve.",
                ).model_dump_json()
            )
            return
        # msg.text = the SM's finalized comment from the review modal —
        # told verbatim so commit_estimate posts exactly what was signed
        # catch field-edit requests that arrived after the proposal —
        # no-op when the chat log hasn't grown since the last pass
        await self._extract_changes(rnd)
        edited_comment = (msg.text or "").strip()
        comment_note = (
            f' The Scrum Master finalized the ticket comment — post it '
            f'verbatim via commit_estimate: "{edited_comment}"'
            if edited_comment
            else ""
        )
        result = await rnd._agent_turn(
            f"Scrum Master {name} approved your estimate of "
            f"{rnd.state.proposed_points} story points. Commit it to "
            f"the ticket with commit_estimate.{comment_note}"
        )
        committed = rnd._apply_result(result)
        if committed:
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

    async def _adjust(self, ws: WebSocket, msg: ClientMessage) -> None:
        name = self._connections.get(ws, "")
        rnd = self._round()
        if rnd is None or rnd.state.phase != SessionPhase.PROPOSED:
            return
        if not self._is_sm(name):
            await ws.send_text(
                ServerMessage(
                    event="error",
                    message="Only the Scrum Master can adjust.",
                ).model_dump_json()
            )
            return
        if msg.value not in FIBONACCI_DECK:
            await ws.send_text(
                ServerMessage(
                    event="error",
                    message="Adjusted estimate must be a Fibonacci value.",
                ).model_dump_json()
            )
            return
        await self._extract_changes(rnd)
        edited_comment = (msg.text or "").strip()
        comment_note = (
            f' The Scrum Master finalized the ticket comment — post it '
            f'verbatim via commit_estimate: "{edited_comment}"'
            if edited_comment
            else ""
        )
        result = await rnd._agent_turn(
            f"Scrum Master {name} adjusted the estimate to {msg.value} "
            f"story points. Commit it to the ticket with "
            f"commit_estimate.{comment_note}"
        )
        committed = rnd._apply_result(result)
        if committed:
            await self._broadcast(
                ServerMessage(
                    event="committed",
                    message=(
                        f"{rnd.ticket.key} estimated at {msg.value} SP"
                    ),
                    state=self.state,
                )
            )
        await rnd.push_agent(result["discussion"])

    async def _propose(self, ws: WebSocket, msg: ClientMessage) -> None:
        name = self._connections.get(ws, "")
        rnd = self._round()
        if rnd is None or rnd.state.phase not in (
            SessionPhase.DISCUSSION,
            SessionPhase.REVEALED,
        ):
            return
        if not self._is_sm(name):
            await ws.send_text(
                ServerMessage(
                    event="error",
                    message="Only the Scrum Master can request a proposal.",
                ).model_dump_json()
            )
            return
        # pull field edits out of the whole discussion first — the
        # review moment is where they surface, not per chat message
        await self._extract_changes(rnd)
        result = await rnd._agent_turn(
            "The Scrum Master requests your proposal now. Weigh the "
            "votes and the discussion, then call propose."
        )
        rnd._apply_result(result)
        await rnd.push_agent(result["discussion"])

    async def _estimate(self, ws: WebSocket, msg: ClientMessage) -> None:
        """REFINING → VOTING: discussion is done, open the cards."""
        name = self._connections.get(ws, "")
        rnd = self._round()
        if rnd is None or rnd.state.phase != SessionPhase.REFINING:
            return
        if not self._is_sm(name):
            await ws.send_text(
                ServerMessage(
                    event="error",
                    message="Only the Scrum Master starts the estimate.",
                ).model_dump_json()
            )
            return
        rnd.state.phase = SessionPhase.VOTING
        await self.push_state()
        result = await rnd._agent_turn(
            "The Scrum Master opened voting — invite everyone to pick a "
            "card or type a number now."
        )
        await rnd.push_agent(result["discussion"])

    async def _review(self, ws: WebSocket, msg: ClientMessage) -> None:
        """SM asks for the field-edit extraction over the collected
        discussion — answers the 'are we done talking?' question."""
        name = self._connections.get(ws, "")
        rnd = self._round()
        if rnd is None or rnd.state.closed:
            return
        if not self._is_sm(name):
            await ws.send_text(
                ServerMessage(
                    event="error",
                    message="Only the Scrum Master reviews changes.",
                ).model_dump_json()
            )
            return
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

    async def _submit_changes(self, ws: WebSocket, msg: ClientMessage) -> None:
        """SM submits the reviewed field edits in one shot — the agent
        polishes each kept value once, then all writes land in Jira."""
        name = self._connections.get(ws, "")
        if not self._is_sm(name):
            await ws.send_text(
                ServerMessage(
                    event="error",
                    message="Only the Scrum Master submits changes.",
                ).model_dump_json()
            )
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
            if edited:
                ch = ch.model_copy(update={"value": edited})
            kept[cid] = ch
        if not kept and not dropped_keys:
            return
        applied, failed = [], []
        if kept:
            # polish all kept values for a ticket in ONE pass — the SM's
            # wording gets cleaned without paying a call per field
            by_ticket: dict[str, dict[str, str]] = {}
            for ch in kept.values():
                by_ticket.setdefault(ch.ticket_key, {})[
                    ch.field
                ] = ch.value
            polished: dict[str, dict[str, str]] = {}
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
                self._settled_changes.add((ch.ticket_key, ch.field))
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
                        if ch.field == "labels":
                            t.labels = sorted(
                                set(
                                    t.labels
                                    + [
                                        s.strip()
                                        for s in final.split(",")
                                        if s.strip()
                                    ]
                                )
                            )
                        else:
                            setattr(t, ch.field, final)
        # queue holds only ids never popped — untouched proposals stay
        self.state.proposed_changes = [
            c for c in self.state.proposed_changes if c.id in queue
        ]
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
            f"{name} submitted field edits — {'; '.join(parts)} on {key}."
        )
        if applied and not failed:
            result = f"Updated {len(applied)} field(s) on {key}."
        elif applied:
            result = (
                f"{len(applied)} updated, {len(failed)} failed on {key}."
            )
        elif failed:
            result = f"Could not write {', '.join(failed)} on {key}."
        else:
            result = f"Rejected {len(dropped_keys)} change(s) on {key}."
        await ws.send_text(
            ServerMessage(
                event="changes_applied",
                message=result,
                state=self.state,
            ).model_dump_json()
        )
        await self.push_state()

    async def _chat(self, ws: WebSocket, msg: ClientMessage) -> None:
        name = self._connections.get(ws, "")
        if not name:
            await ws.send_text(
                ServerMessage(
                    event="error",
                    message="Join first — then you can chat.",
                ).model_dump_json()
            )
            return
        question = (msg.text or "").strip()
        if not question:
            return
        rnd = self._round()
        # a private ask (pm flag or "/pm ..." prefix) routes to that
        # person's own 1:1 memory — structurally invisible to everyone
        # else; never enters any shared log or agent history. Checked
        # BEFORE the vote shortcut: a private "8" is a question, not a vote
        private = msg.pm or question.lower().startswith("/pm ")
        if private:
            # private memory is keyed by identity — anonymous "Someone"
            # sockets would share one memory and each other's whispers
            if not self._connections.get(ws):
                await ws.send_text(
                    ServerMessage(
                        event="error",
                        message="Join first, then ask privately.",
                    ).model_dump_json()
                )
                return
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
        asyncio.create_task(self._flush_chat(self._chat_gen))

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
            import traceback
            traceback.print_exc()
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
            try:
                # round scope if one is open, else meeting scope
                result = await (
                    rnd._agent_turn(event)
                    if rnd is not None
                    else self._agent_turn(event)
                )
            except Exception:
                import traceback
                traceback.print_exc()
                await self._broadcast(
                    ServerMessage(
                        event="error",
                        message="The facilitator hit an error — "
                        "check the backend log.",
                    )
                )
                return
            reply = result.get("discussion")
            text = f"{questions}\n\n{reply}" if reply else questions
            if rnd is not None:
                await rnd.push_agent(text)
            else:
                await self._line(text)


class RoomManager:
    """Creates/tracks sessions; one per estimation meeting."""

    def __init__(self, store: JiraClient):
        self._store = store
        self._rooms: dict[str, Meeting] = {}

    def create(self) -> Meeting:
        session_id = uuid.uuid4().hex[:8]
        room = Meeting(session_id, self._store)
        self._rooms[session_id] = room
        return room

    def get(self, session_id: str) -> Optional[Meeting]:
        return self._rooms.get(session_id)

    def list_sessions(self) -> list[SessionState]:
        return [r.state for r in self._rooms.values()]
