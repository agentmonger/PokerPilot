"""FastAPI entrypoint: REST for tickets/sessions, WebSocket for rooms."""
from __future__ import annotations

import json
import os

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from app import BACKEND_ROOT
from app.jira import LocalTicketStore
from app.models import ClientMessage, Ticket
from app.voice import router as voice_router
from app.ws import RoomManager

load_dotenv(os.path.join(BACKEND_ROOT, ".env"))

tickets_file = os.getenv(
    "TICKETS_FILE", os.path.join(BACKEND_ROOT, "data", "tickets.json")
)
if not os.path.isabs(tickets_file):
    tickets_file = os.path.join(BACKEND_ROOT, tickets_file)

store = LocalTicketStore(tickets_file)
rooms = RoomManager(store)

app = FastAPI(title="ScrumAI", version="0.1.0")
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

@app.get("/api/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/api/tickets", response_model=list[Ticket])
def list_tickets() -> list[Ticket]:
    return store.list_tickets()


@app.get("/api/tickets/{key}", response_model=Ticket)
def get_ticket(key: str) -> Ticket:
    ticket = store.get_ticket(key)
    if ticket is None:
        raise HTTPException(404, f"Ticket {key} not found")
    return ticket


class CreateSessionRequest(BaseModel):
    ticket_key: str


@app.post("/api/sessions")
def create_session(req: CreateSessionRequest) -> dict:
    room = rooms.create(req.ticket_key)
    if room is None:
        raise HTTPException(404, f"Ticket {req.ticket_key} not found")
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
