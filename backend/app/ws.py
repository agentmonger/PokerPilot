"""Planning-poker room manager: sessions, connections, phase transitions."""
from __future__ import annotations

import asyncio
import os
import uuid
from typing import Optional

from fastapi import WebSocket

from langchain_core.messages import HumanMessage

from app.agent import agent_step
from app.agent.graph import AgentState
from app.jira import JiraClient
from app.models import (
    ClientMessage,
    FIBONACCI_DECK,
    Participant,
    ServerMessage,
    SessionPhase,
    SessionState,
    Ticket,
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


class Room:
    """One planning-poker session: state + connected websockets."""

    def __init__(self, session_id: str, ticket: Ticket, store: JiraClient):
        self.state = SessionState(session_id=session_id, ticket_key=ticket.key)
        self.ticket = ticket
        self._store = store
        self._connections: dict[WebSocket, str] = {}  # ws -> participant name
        self._lock = asyncio.Lock()
        self._scrub_idx = 0  # messages before this index are whisper-clean
        self._chat_pending: list[tuple[str, str]] = []
        self._chat_gen = 0  # debounce generation — superseded flushes exit
        # agent-side state: conversation memory + session context for tools
        self._agent: AgentState = {
            "ticket": ticket,
            "store": store,
            "messages": [],
        }

    # ---------- agent turn ----------

    async def _agent_turn(self, text: str) -> dict:
        """Feed one session event to the facilitator agent. The agent
        fetches whatever data it needs via tools and replies."""
        self._agent["votes"] = self.state.votes
        self._agent["participants"] = self.state.participants
        self._agent["discussion_notes"] = self.state.discussion_notes
        # per-turn decision flags — set fresh by the agent's tool calls
        self._agent["needs_discussion"] = False
        self._agent["reveal_votes"] = False
        self._agent["committed_points"] = None
        self._agent["proposed_points"] = None
        self._agent["whispers"] = []
        self._agent["messages"] = [
            *self._agent.get("messages", []),
            # phase context keeps the agent grounded — without it the
            # model guesses whether we're voting, discussing or done
            HumanMessage(
                f"[phase: {self.state.phase.value}] {text}"
            ),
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
        # add_note may have appended — the agent owns what gets captured
        self.state.discussion_notes = result.get(
            "discussion_notes", self.state.discussion_notes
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

    async def push_agent(self, text: str | None) -> None:
        if not text:
            return  # whisper-only turns produce no public message
        self.state.agent_log.append(text)
        await self._broadcast(
            ServerMessage(event="agent", message=text, state=self.state)
        )

    async def _whisper(self, name: str, text: str) -> None:
        """Send an agent message to ONE participant's socket — never lands
        in agent_log, so the rest of the room never sees it."""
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

    # ---------- connection lifecycle ----------

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self._connections[ws] = ""
        await ws.send_text(
            ServerMessage(event="state", state=self.state).model_dump_json()
        )

    async def disconnect(self, ws: WebSocket) -> None:
        name = self._connections.pop(ws, "")
        if not name:
            return
        self.state.participants = [
            p for p in self.state.participants if p.name != name
        ]
        self.state.votes.pop(name, None)
        event = f"{name} left the session."
        # if the leaver was the last pending voter, the remaining votes
        # are now complete — fold the reveal signal into the same turn
        complete = False
        if self.state.phase == SessionPhase.VOTING:
            voters = [
                p.name
                for p in self.state.participants
                if not p.is_scrum_master
            ]
            complete = bool(voters) and all(
                n in self.state.votes for n in voters
            )
            if complete:
                event += (
                    " All remaining votes are in. Call reveal, then "
                    "decide whether the spread needs discussion or you "
                    "can propose an estimate."
                )
        result = await self._agent_turn(event)
        if complete:
            if result.get("reveal_votes"):
                self.state.phase = SessionPhase.REVEALED
                await self.push_state()
            if result.get("needs_discussion"):
                self.state.phase = SessionPhase.DISCUSSION
            elif result.get("proposed_points") is not None:
                self.state.proposed_points = result["proposed_points"]
                self.state.phase = SessionPhase.PROPOSED
        await self.push_agent(result["discussion"])

    # ---------- client actions ----------

    async def handle(self, ws: WebSocket, msg: ClientMessage) -> None:
        async with self._lock:
            handler = {
                "join": self._join,
                "start": self._start,
                "vote": self._vote,
                "approve": self._approve,
                "adjust": self._adjust,
                "propose": self._propose,
                "chat": self._chat,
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

    async def _join(self, ws: WebSocket, msg: ClientMessage) -> None:
        name = (msg.name or "").strip()
        if not name:
            await ws.send_text(
                ServerMessage(
                    event="error", message="Join requires a name."
                ).model_dump_json()
            )
            return
        prev = self._connections.get(ws, "")
        self._connections[ws] = name
        if prev and prev != name:
            # same socket re-joining under a different name — drop the stale
            # participant so it can't block "waiting on" forever
            self.state.participants = [
                p for p in self.state.participants if p.name != prev
            ]
            v = self.state.votes.pop(prev, None)
            if v is not None:
                self.state.votes.setdefault(name, v)
        if not any(p.name == name for p in self.state.participants):
            self.state.participants.append(
                Participant(name=name, is_scrum_master=msg.is_scrum_master)
            )
            role = "Scrum Master" if msg.is_scrum_master else "team member"
            result = await self._agent_turn(
                f"{name} joined the session as {role}."
            )
            await self.push_agent(result["discussion"])
        else:
            # re-joining under the same name — just update role/socket
            for p in self.state.participants:
                if p.name == name:
                    p.is_scrum_master = msg.is_scrum_master
            await self.push_state()

    async def _start(self, ws: WebSocket, msg: ClientMessage) -> None:
        if self.state.phase != SessionPhase.LOBBY:
            return
        self.state.phase = SessionPhase.VOTING
        self.state.votes = {}
        await self.push_state()
        result = await self._agent_turn(
            "A new round has started. Present the ticket to the team "
            "and ask for votes.",
        )
        await self.push_agent(result["discussion"])

    async def _vote(self, ws: WebSocket, msg: ClientMessage) -> None:
        if self.state.phase != SessionPhase.VOTING:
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
        self.state.votes[name] = msg.value
        voters = [
            p.name for p in self.state.participants if not p.is_scrum_master
        ]
        pending = [n for n in voters if n not in self.state.votes]
        if pending:
            # generic ack — the agent only wakes once voting is complete
            await self.push_agent(
                f"{name} voted. Waiting on: {', '.join(pending)}."
            )
            return
        # all votes in -> the agent reveals and analyzes
        result = await self._agent_turn(
            "All votes are in. Call reveal, then decide whether the "
            "spread needs discussion or you can propose an estimate."
        )
        if result.get("reveal_votes"):
            self.state.phase = SessionPhase.REVEALED
            await self.push_state()
        if result.get("needs_discussion"):
            self.state.phase = SessionPhase.DISCUSSION
        elif result.get("proposed_points") is not None:
            self.state.proposed_points = result["proposed_points"]
            self.state.phase = SessionPhase.PROPOSED
        await self.push_agent(result["discussion"])

    async def _approve(self, ws: WebSocket, msg: ClientMessage) -> None:
        name = self._connections.get(ws, "")
        if self.state.phase != SessionPhase.PROPOSED:
            return
        if not self._is_sm(name):
            await ws.send_text(
                ServerMessage(
                    event="error",
                    message="Only the Scrum Master can approve.",
                ).model_dump_json()
            )
            return
        result = await self._agent_turn(
            f"Scrum Master {name} approved your estimate of "
            f"{self.state.proposed_points} story points. Commit it to "
            f"the ticket with commit_estimate."
        )
        if result.get("committed_points") is not None:
            await self._finish_commit(result["committed_points"])
        await self.push_agent(result["discussion"])

    async def _adjust(self, ws: WebSocket, msg: ClientMessage) -> None:
        name = self._connections.get(ws, "")
        if self.state.phase != SessionPhase.PROPOSED:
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
        result = await self._agent_turn(
            f"Scrum Master {name} adjusted the estimate to {msg.value} "
            f"story points. Commit it to the ticket with commit_estimate."
        )
        if result.get("committed_points") is not None:
            await self._finish_commit(result["committed_points"])
        await self.push_agent(result["discussion"])

    async def _propose(self, ws: WebSocket, msg: ClientMessage) -> None:
        name = self._connections.get(ws, "")
        if self.state.phase not in (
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
        result = await self._agent_turn(
            "The Scrum Master requests your proposal now. Weigh the "
            "votes and the discussion, then call propose.",
        )
        if result.get("proposed_points") is not None:
            self.state.proposed_points = result["proposed_points"]
            self.state.phase = SessionPhase.PROPOSED
        await self.push_agent(result["discussion"])

    async def _chat(self, ws: WebSocket, msg: ClientMessage) -> None:
        name = self._connections.get(ws, "") or "Someone"
        question = (msg.text or "").strip()
        if not question:
            return
        # a bare number typed while voting is open is a vote, not chat —
        # route it through _vote so all guards (SM, Fibonacci) apply
        if (
            self.state.phase == SessionPhase.VOTING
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
        self._chat_pending.append((name, question))
        self._chat_gen += 1
        asyncio.create_task(self._flush_chat(self._chat_gen))

    async def _flush_chat(self, gen: int) -> None:
        """Debounce window: wait, then batch every queued chat into a
        single agent turn. A newer message bumps _chat_gen — superseded
        flushes exit here, and the lock serializes with normal events."""
        await asyncio.sleep(_chat_debounce())
        async with self._lock:
            if gen != self._chat_gen or not self._chat_pending:
                return
            batch, self._chat_pending = self._chat_pending, []
            event = "\n".join(
                f"[chat — opinion, not a vote] {n}: {q}"
                for n, q in batch
            )
            questions = "\n".join(
                f"**{n} asked:** {q}" for n, q in batch
            )
            try:
                result = await self._agent_turn(event)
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
            await self.push_agent(
                f"{questions}\n\n{reply}" if reply else questions
            )

    # ---------- commit broadcast ----------

    async def _finish_commit(self, points: int) -> None:
        """The agent already wrote to the store via commit_estimate —
        Python only updates room state and broadcasts."""
        self.state.proposed_points = points
        self.state.phase = SessionPhase.COMMITTED
        self.state.committed = True
        await self._broadcast(
            ServerMessage(
                event="committed",
                message=f"{self.ticket.key} estimated at {points} SP",
                state=self.state,
            )
        )


class RoomManager:
    """Creates/tracks rooms; one per estimation session."""

    def __init__(self, store: JiraClient):
        self._store = store
        self._rooms: dict[str, Room] = {}

    def create(self, ticket_key: str) -> Optional[Room]:
        ticket = self._store.get_ticket(ticket_key)
        if ticket is None:
            return None
        session_id = uuid.uuid4().hex[:8]
        room = Room(session_id, ticket, self._store)
        self._rooms[session_id] = room
        return room

    def get(self, session_id: str) -> Optional[Room]:
        return self._rooms.get(session_id)

    def list_sessions(self) -> list[SessionState]:
        return [r.state for r in self._rooms.values()]
