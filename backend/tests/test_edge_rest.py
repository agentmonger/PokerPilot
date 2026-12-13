"""Edge suite — the HTTP surface: health, session creation, ticket
fetch, plus the WebSocket entry path (unknown session, bad JSON,
unknown actions). Runs against DemoStore — no Jira, no Ollama."""
import os

import pytest

os.environ.setdefault("DEMO_MODE", "1")  # before app.main reads env

from fastapi.testclient import TestClient  # noqa: E402
from starlette.websockets import WebSocketDisconnect  # noqa: E402

from app.main import app  # noqa: E402


@pytest.fixture(scope="module")
def client():
    return TestClient(app)


def _make_session(client) -> str:
    r = client.post("/api/sessions")
    assert r.status_code == 200
    return r.json()["session_id"]


def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_create_session_returns_id(client):
    sid = _make_session(client)
    assert isinstance(sid, str) and len(sid) >= 10


def test_get_ticket_demo_mode(client):
    r = client.get("/api/tickets/DEMO-1")
    assert r.status_code == 200
    assert r.json()["key"] == "DEMO-1"


def test_get_ticket_404(client):
    r = client.get("/api/tickets/NOPE-99")
    assert r.status_code == 404


def test_session_enumeration_is_gone(client):
    """Sessions must not be listable — the invite link is the only key."""
    r = client.get("/api/sessions")
    assert r.status_code in (404, 405)


def test_arbitrary_jql_endpoint_is_gone(client):
    """Raw JQL outside a session must not be reachable — it was an
    unauthenticated read of the whole backlog."""
    r = client.get("/api/tickets", params={"jql": "project = DEMO"})
    assert r.status_code == 404
    # "ask" resolves as a ticket key under /api/tickets/{key} — a POST
    # has no route there at all, so 404/405 both mean "endpoint gone"
    r = client.post("/api/tickets/ask", json={"text": "all bugs"})
    assert r.status_code in (404, 405)


def test_ws_unknown_session_closes_4404(client):
    with pytest.raises(WebSocketDisconnect) as exc:
        with client.websocket_connect("/ws/does-not-exist") as ws:
            ws.receive_text()
    assert exc.value.code == 4404


def test_ws_malformed_json_errors(client):
    sid = _make_session(client)
    with client.websocket_connect(f"/ws/{sid}") as ws:
        ws.send_text("this is not json")
        msg = ws.receive_json()
        assert msg["event"] == "error"


def test_ws_unknown_action_errors(client):
    sid = _make_session(client)
    with client.websocket_connect(f"/ws/{sid}") as ws:
        ws.send_json({"action": "detonate"})
        msg = ws.receive_json()
        assert msg["event"] == "error"
        assert "Unknown action" in msg["message"]


def test_ws_join_admits_first_participant(client):
    """First joiner to an empty room goes straight in — the 'joined'
    event carries their final name."""
    sid = _make_session(client)
    with client.websocket_connect(f"/ws/{sid}") as ws:
        ws.send_json({"action": "join", "name": "boss", "uid": "t1"})
        events = [ws.receive_json()["event"] for _ in range(2)]
        assert "joined" in events
        assert "agent" in events  # "boss joined as ..." session line
