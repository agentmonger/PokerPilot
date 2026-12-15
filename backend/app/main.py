# Copyright (C) 2026 PokerPilot contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""FastAPI entrypoint: REST for tickets/sessions, WebSocket for rooms."""
from __future__ import annotations

import json
import logging
import os

from dotenv import load_dotenv
from fastapi import (
    FastAPI,
    HTTPException,
    Request,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.middleware.cors import CORSMiddleware

from app import BACKEND_ROOT
from app.jira.jira_client import JiraRestClient
from app.models import ClientMessage, Ticket
from app.ratelimit import RateLimiter, client_key
from app.voice import router as voice_router
from app.ws import RoomManager

load_dotenv(os.path.join(BACKEND_ROOT, ".env"))
logging.basicConfig(level=logging.INFO)
log = logging.getLogger(__name__)

if os.getenv("DEMO_MODE", "").lower() in ("1", "true", "yes"):
    from app.jira.demo_store import DemoStore

    store = DemoStore()
    log.info("DEMO_MODE: serving canned tickets — nothing touches real Jira")
elif not os.getenv("JIRA_DOMAIN"):
    raise RuntimeError(
        "JIRA_DOMAIN is not set — configure JIRA_DOMAIN, JIRA_EMAIL and "
        "JIRA_API_TOKEN in backend/.env (see backend/.env.example), or "
        "set DEMO_MODE=1 to try the app with canned tickets."
    )
else:
    store = JiraRestClient()
    log.info("Jira store: %s", os.environ["JIRA_DOMAIN"])
rooms = RoomManager(store)
# resurrect sessions left by the last process — a restart or --reload
# no longer kills live meetings (snapshots persist under PERSIST_DIR)
rooms.load()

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
#
# Deliberately narrow: every endpoint here is one the UI actually calls.
# Sessions are capability-URL rooms — no endpoint may enumerate them or
# run JQL outside a session's SM-gated search.
#
# Per-IP token buckets bound the two doors a script could hammer:
# session creation (each POST mints a room) and ticket fetches (each
# GET is a real Jira REST call). RATE_*_RPM=0 disables (local dev/tests).
_sessions_rl = RateLimiter("RATE_SESSIONS_RPM", "RATE_SESSIONS_BURST", 20, 10)
_tickets_rl = RateLimiter("RATE_TICKETS_RPM", "RATE_TICKETS_BURST", 120, 30)


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/api/tickets/{key}", response_model=Ticket)
def get_ticket(key: str, request: Request) -> Ticket:
    if not _tickets_rl.allow(client_key(request)):
        raise HTTPException(429, "Slow down — too many ticket lookups.")
    ticket = store.get_ticket(key)
    if ticket is None:
        raise HTTPException(404, f"Ticket {key} not found")
    return ticket


@app.post("/api/sessions")
def create_session(request: Request) -> dict:
    if not _sessions_rl.allow(client_key(request)):
        raise HTTPException(429, "Slow down — too many new sessions.")
    room = rooms.create()
    if room is None:
        raise HTTPException(
            429, "Service at capacity — try again shortly."
        )
    return {"session_id": room.state.session_id}


# --------------------------- WebSocket ----------------------------
#
# Frames are bounded BEFORE parsing — handle()'s per-socket buckets
# only see well-formed ClientMessages, so garbage on the wire would
# otherwise bypass throttling entirely (each bad frame even earns an
# error echo — free amplification). Oversized frames close 1009; too
# many unparseable frames close 4400.
_MAX_WS_FRAME = 256 * 1024  # biggest legit msg is submit_changes edits
_MAX_BAD_FRAMES = 20


@app.websocket("/ws/{session_id}")
async def session_ws(websocket: WebSocket, session_id: str) -> None:
    room = rooms.get(session_id)
    if room is None:
        # accept BEFORE close — a close on an unaccepted socket is an
        # HTTP 403 rejection, so the browser would never see code 4404
        await websocket.accept()
        await websocket.close(code=4404)
        return
    if rooms.sockets_full():
        # global capacity — 4431 so the client shows "service busy",
        # not the per-room 4429 "session full"
        await websocket.accept()
        await websocket.close(code=4431)
        return

    await room.connect(websocket)
    bad_frames = 0
    try:
        while True:
            raw = await websocket.receive_text()
            if len(raw) > _MAX_WS_FRAME:
                await websocket.close(code=1009)
                break
            try:
                msg = ClientMessage(**json.loads(raw))
            except Exception as exc:
                bad_frames += 1
                if bad_frames >= _MAX_BAD_FRAMES:
                    await websocket.close(code=4400)
                    break
                await websocket.send_text(
                    json.dumps(
                        {"event": "error", "message": f"Bad message: {exc}"}
                    )
                )
                continue
            bad_frames = 0  # valid frame resets the streak
            try:
                await room.handle(websocket, msg)
            except Exception:
                log.exception("error handling ws message")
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
        pass
    finally:
        # disconnect() owns roster cleanup — any exit path that skips it
        # (oversize close, handler crash, send failure) would leak the
        # socket in _connections until the room's TTL eviction
        await room.disconnect(websocket)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "app.main:app",
        host=os.getenv("SERVER_HOST", "0.0.0.0"),
        port=int(os.getenv("SERVER_PORT", "8001")),
        reload=True,
    )
