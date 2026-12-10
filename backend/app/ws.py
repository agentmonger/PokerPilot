"""Planning-poker room manager: sessions, connections, phase transitions."""
from __future__ import annotations

import asyncio
import uuid
from typing import Optional

from fastapi import WebSocket

from langchain_core.messages import HumanMessage

from app.agent import agent_step
from app.agent.prompts import COMMIT_COMMENT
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


class Room:
    """One planning-poker session: state + connected websockets."""

    def __init__(self, session_id: str, ticket: Ticket, store: JiraClient):
        self.state = SessionState(session_id=session_id, ticket_key=ticket.key)
        self.ticket = ticket
        self._store = store
        self._connections: dict[WebSocket, str] = {}  # ws -> participant name
        self._lock = asyncio.Lock()
        # agent-side state: conversation memory + session context for tools
        self._agent: dict = {"ticket": ticket, "messages": []}

    # ---------- agent turn ----------

    async def _agent_turn(self, text: str) -> dict:
        """Feed one session event to the facilitator agent. The agent
        fetches whatever data it needs via tools and replies."""
        self._agent["votes"] = self.state.votes
        self._agent["discussion_notes"] = self.state.discussion_notes
        self._agent["messages"] = [
            *self._agent.get("messages", []),
            HumanMessage(text),
        ]
        result = await asyncio.to_thread(agent_step, self._agent)
        self._agent["messages"] = result.get(
            "messages", self._agent["messages"]
        )
        return result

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

    async def push_agent(self, text: str) -> None:
        self.state.agent_log.append(text)
        await self._broadcast(
            ServerMessage(event="agent", message=text, state=self.state)
        )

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
        await self.push_agent(f"{name} left the session.")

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
            await self.push_agent(f"{name} joined as {role}.")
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
        if not name or msg.value not in FIBONACCI_DECK:
            await ws.send_text(
                ServerMessage(
                    event="error",
                    message="Join first, then vote a Fibonacci value.",
                ).model_dump_json()
            )
            return
        self.state.votes[name] = msg.value
        pending = [
            p.name
            for p in self.state.participants
            if p.name not in self.state.votes and not p.is_scrum_master
        ]
        if pending:
            await self.push_agent(
                f"{name} voted. Waiting on: {', '.join(pending)}."
            )
        else:
            await self.push_state()

        # everyone voted? -> reveal + analyze
        # (votes-based check so an SM-only room can still complete)
        if not pending and self.state.votes:
            self.state.phase = SessionPhase.REVEALED
            await self.push_state()
            result = await self._agent_turn(
                "All votes are in. Fetch them and decide whether the "
                "spread needs discussion or you can propose an estimate.",
            )
            self.state.proposed_points = result.get("proposed_points")
            # the agent decided: discuss the spread or propose directly
            self.state.phase = (
                SessionPhase.DISCUSSION
                if result.get("needs_discussion")
                else SessionPhase.PROPOSED
            )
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
        await self._commit(points=self.state.proposed_points, approver=name)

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
        await self._commit(points=msg.value, approver=name)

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
        self.state.proposed_points = result.get("proposed_points")
        self.state.phase = SessionPhase.PROPOSED
        await self.push_agent(result["discussion"])

    async def _chat(self, ws: WebSocket, msg: ClientMessage) -> None:
        name = self._connections.get(ws, "") or "Someone"
        question = (msg.text or "").strip()
        if not question:
            return
        # reasoning shared during discussion feeds the agent's proposal
        if self.state.phase in (
            SessionPhase.DISCUSSION,
            SessionPhase.REVEALED,
        ):
            self.state.discussion_notes.append(f"{name}: {question}")
        result = await self._agent_turn(
            "chat", f"{name} asks: {question}"
        )
        reply = result["discussion"]
        await self.push_agent(f"**{name} asked:** {question}\n\n{reply}")

    # ---------- commit to ticket store ----------

    async def _commit(self, points: Optional[int], approver: str) -> None:
        if points is None:
            return
        self._store.set_story_points(self.ticket.key, points)
        vote_str = ", ".join(
            f"{v}: {p}" for v, p in self.state.votes.items()
        )
        self._store.add_comment(
            self.ticket.key,
            COMMIT_COMMENT.format(
                points=points, votes=vote_str, approver=approver
            ),
        )
        self.state.proposed_points = points
        self.state.phase = SessionPhase.COMMITTED
        self.state.committed = True
        await self.push_agent(
            f"Estimate of **{points}** story points approved by "
            f"{approver} and written to {self.ticket.key}."
        )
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
