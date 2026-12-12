# Copyright (C) 2026 PokerPilot contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""FastAPI entrypoint: REST for tickets/sessions, WebSocket for rooms."""
from __future__ import annotations

import json
import os

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from app import BACKEND_ROOT
from app.jira.jira_client import JiraRestClient
from app.models import ClientMessage, Ticket
from app.voice import router as voice_router
from app.ws import RoomManager

load_dotenv(os.path.join(BACKEND_ROOT, ".env"))

if os.getenv("DEMO_MODE", "").lower() in ("1", "true", "yes"):
    from app.jira.demo_store import DemoStore

    store = DemoStore()
    print("DEMO_MODE: serving canned tickets — nothing touches real Jira")
elif not os.getenv("JIRA_DOMAIN"):
    raise RuntimeError(
        "JIRA_DOMAIN is not set — configure JIRA_DOMAIN, JIRA_EMAIL and "
        "JIRA_API_TOKEN in backend/.env (see backend/.env.example), or "
        "set DEMO_MODE=1 to try the app with canned tickets."
    )
else:
    store = JiraRestClient()
    print(f"Jira store: {os.environ['JIRA_DOMAIN']}")
rooms = RoomManager(store)

app = FastAPI(title="PokerPilot", version="0.1.0")
app.include_router(voice_router)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        o.strip()
        for o in os.getenv(
            "CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173"
        ).split(",")
        if o.strip()
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ------------------------------ REST ------------------------------

class AskRequest(BaseModel):
    text: str


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/api/tickets", response_model=list[Ticket])
def list_tickets(jql: str | None = None) -> list[Ticket]:
    try:
        return store.list_tickets(jql)
    except Exception as e:
        # surface store/Jira query errors (bad JQL etc.) to the UI
        raise HTTPException(400, f"Ticket query failed: {e}") from e


@app.post("/api/tickets/ask")
def ask_tickets(req: AskRequest) -> dict:
    """Natural-language search: LLM translates to JQL, then runs it.
    Always returns the generated JQL so the UI can show/edit it — even
    when Jira rejects it."""
    from app.jira.nl_query import to_jql

    try:
        statuses = store.list_statuses()
    except Exception:
        statuses = []
    def _check(j: str) -> str | None:
        try:
            store.list_tickets(j)
            return None
        except Exception as e:
            return str(e)

    try:
        # validate= lets the model fix its own rejected JQL once
        jql = to_jql(req.text, statuses=statuses, validate=_check)
    except RuntimeError as e:
        raise HTTPException(503, str(e)) from e
    try:
        tickets = store.list_tickets(jql)
        error = None
    except Exception as e:
        tickets, error = [], f"Ticket query failed: {e}"
    return {
        "jql": jql,
        "tickets": [t.model_dump(mode="json") for t in tickets],
        "error": error,
    }


@app.get("/api/tickets/{key}", response_model=Ticket)
def get_ticket(key: str) -> Ticket:
    ticket = store.get_ticket(key)
    if ticket is None:
        raise HTTPException(404, f"Ticket {key} not found")
    return ticket


@app.post("/api/sessions")
def create_session() -> dict:
    room = rooms.create()
    return {"session_id": room.state.session_id}


@app.get("/api/sessions")
def list_sessions() -> list[dict]:
    return [
        s.model_dump(mode="json") for s in rooms.list_sessions()
    ]


# --------------------------- WebSocket ----------------------------

@app.websocket("/ws/{session_id}")
async def session_ws(websocket: WebSocket, session_id: str) -> None:
    room = rooms.get(session_id)
    if room is None:
        # accept BEFORE close — a close on an unaccepted socket is an
        # HTTP 403 rejection, so the browser would never see code 4404
        await websocket.accept()
        await websocket.close(code=4404)
        return

    await room.connect(websocket)
    try:
        while True:
            raw = await websocket.receive_text()
            try:
                msg = ClientMessage(**json.loads(raw))
            except Exception as exc:
                await websocket.send_text(
                    json.dumps(
                        {"event": "error", "message": f"Bad message: {exc}"}
                    )
                )
                continue
            try:
                await room.handle(websocket, msg)
            except Exception:
                import traceback
                traceback.print_exc()
                await websocket.send_text(
                    json.dumps(
                        {
                            "event": "error",
                            "message": "The facilitator hit an error — "
                            "check the backend log.",
                        }
                    )
                )
    except WebSocketDisconnect:
        await room.disconnect(websocket)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "app.main:app",
        host=os.getenv("SERVER_HOST", "0.0.0.0"),
        port=int(os.getenv("SERVER_PORT", "8001")),
        reload=True,
    )
