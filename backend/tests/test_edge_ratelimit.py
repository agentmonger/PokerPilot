"""Edge suite — abuse limits: the REST per-IP buckets and the WS
per-socket throttles. Limits are env-tuned; these tests set tight
values and restore the suite-wide disabled defaults afterwards.

Runs against DemoStore — no Jira, no Ollama."""
import os

import pytest

os.environ.setdefault("DEMO_MODE", "1")  # before app.main reads env

from fastapi.testclient import TestClient  # noqa: E402
from starlette.websockets import WebSocketDisconnect  # noqa: E402

import app.main as main_mod  # noqa: E402
import app.ws as ws_mod  # noqa: E402
from app.models import ClientMessage  # noqa: E402
from app.ratelimit import RateLimiter  # noqa: E402

from conftest import FakeStore, FakeWS, run  # noqa: E402


@pytest.fixture
def client():
    return TestClient(main_mod.app)


# ------------------------------ unit -------------------------------

def test_bucket_denies_after_burst(monkeypatch):
    rl = RateLimiter("X_RATE", "X_BURST", 60, 3)
    monkeypatch.setenv("X_RATE", "60")
    monkeypatch.setenv("X_BURST", "3")
    assert [rl.allow("ip") for _ in range(3)] == [True, True, True]
    assert rl.allow("ip") is False
    # a different caller gets their own bucket
    assert rl.allow("other") is True


def test_bucket_refills_over_time(monkeypatch):
    rl = RateLimiter("X_RATE", "X_BURST", 6000, 1)
    monkeypatch.setenv("X_RATE", "6000")  # 100/sec — refills fast
    monkeypatch.setenv("X_BURST", "1")
    assert rl.allow("ip") is True
    assert rl.allow("ip") is False
    import time

    time.sleep(0.02)
    assert rl.allow("ip") is True


def test_bucket_disabled_when_rate_zero():
    rl = RateLimiter("X_RATE", "X_BURST", 0, 1)
    assert all(rl.allow("ip") for _ in range(50))


def test_client_key_falls_back():
    from app.ratelimit import client_key

    class NoClient:
        client = None

    assert client_key(NoClient()) == "unknown"


# ------------------------------ REST -------------------------------

def test_sessions_rate_limited(client, monkeypatch):
    monkeypatch.setenv("RATE_SESSIONS_RPM", "1")
    monkeypatch.setenv("RATE_SESSIONS_BURST", "1")
    main_mod._sessions_rl.reset()
    try:
        assert client.post("/api/sessions").status_code == 200
        r = client.post("/api/sessions")
        assert r.status_code == 429
        assert "Slow down" in r.json()["detail"]
    finally:
        main_mod._sessions_rl.reset()


def test_tickets_rate_limited(client, monkeypatch):
    monkeypatch.setenv("RATE_TICKETS_RPM", "1")
    monkeypatch.setenv("RATE_TICKETS_BURST", "1")
    main_mod._tickets_rl.reset()
    try:
        assert client.get("/api/tickets/DEMO-1").status_code == 200
        r = client.get("/api/tickets/DEMO-1")
        assert r.status_code == 429
    finally:
        main_mod._tickets_rl.reset()


# ------------------------------- WS --------------------------------

def test_ws_message_flood_throttled(monkeypatch):
    monkeypatch.setenv("RATE_WS_MSG_RPM", "2")
    monkeypatch.setenv("RATE_WS_MSG_BURST", "2")
    m = ws_mod.Meeting("s1", FakeStore())
    ws = FakeWS()
    run(m.connect(ws))
    # the join itself is budgeted — burst of 2 covers join + one more
    run(m.handle(ws, ClientMessage(action="join", name="dev", uid="u1")))
    run(m.handle(ws, ClientMessage(action="chat", text="hi")))
    ws.clear()
    run(m.handle(ws, ClientMessage(action="vote", points=5)))
    assert any("Slow down" in e for e in ws.errors())


def test_ws_expensive_flood_throttled(monkeypatch):
    """Cheap actions still flow while LLM/Jira-bound ones get cut."""
    monkeypatch.setenv("RATE_WS_EXPENSIVE_RPM", "1")
    monkeypatch.setenv("RATE_WS_EXPENSIVE_BURST", "1")
    m = ws_mod.Meeting("s1", FakeStore())
    ws = FakeWS()
    run(m.connect(ws))
    run(
        m.handle(
            ws,
            ClientMessage(
                action="join", name="sm", uid="u1", is_scrum_master=True
            ),
        )
    )
    # join isn't expensive; first search consumes the single token,
    # the second search is refused — votes keep working throughout
    run(m.handle(ws, ClientMessage(action="search", text="x")))
    ws.clear()
    run(m.handle(ws, ClientMessage(action="search", text="y")))
    assert any("rate-limited" in e for e in ws.errors())
    ws.clear()
    run(m.handle(ws, ClientMessage(action="chat", text="still denied")))
    # chat is also expensive and still denied — but the notice fires
    # once per 10s so repeats drop silently (no error amplification)
    assert ws.errors() == []


def test_throttle_notice_cooldown(monkeypatch):
    """First denial notifies; repeats within 10s drop silently; a later
    denial notifies again."""
    monkeypatch.setenv("RATE_WS_EXPENSIVE_RPM", "1")
    monkeypatch.setenv("RATE_WS_EXPENSIVE_BURST", "0")
    m = ws_mod.Meeting("s1", FakeStore())
    ws = FakeWS()
    run(m.connect(ws))
    run(m.handle(ws, ClientMessage(action="join", name="dev", uid="u1")))
    msg = ClientMessage(action="chat", text="x")
    run(m.handle(ws, msg))
    assert len(ws.errors()) == 1          # first denial is told
    ws.clear()
    run(m.handle(ws, msg))
    assert ws.errors() == []              # repeat drops silently
    m._rl_notice[ws] -= 20                # age the notice past 10s
    run(m.handle(ws, msg))
    assert len(ws.errors()) == 1          # ...then it's told again


def test_pending_join_queue_capped():
    m = ws_mod.Meeting("s1", FakeStore())
    sm = FakeWS()
    run(m.connect(sm))
    run(m.handle(sm, ClientMessage(action="join", name="sm", uid="s", is_scrum_master=True)))
    for i in range(ws_mod._MAX_PENDING):
        w = FakeWS()
        run(m.connect(w))
        run(m.handle(w, ClientMessage(action="join", name=f"p{i}", uid=f"u{i}")))
    assert len(m._pending) == ws_mod._MAX_PENDING
    extra = FakeWS()
    run(m.connect(extra))
    run(m.handle(extra, ClientMessage(action="join", name="late", uid="u9")))
    assert any("queue is full" in e for e in extra.errors())


def test_socket_cap_closes_newcomers():
    m = ws_mod.Meeting("s1", FakeStore())
    socks = [FakeWS() for _ in range(ws_mod._MAX_SOCKETS)]
    for w in socks:
        run(m.connect(w))
    overflow = FakeWS()
    run(m.connect(overflow))
    assert overflow.closed == 4429


def test_member_cap_refuses_admit():
    from app.models import Participant

    m = ws_mod.Meeting("s1", FakeStore())
    m.state.participants = [
        Participant(name=f"p{i}", is_scrum_master=False)
        for i in range(ws_mod._MAX_MEMBERS)
    ]
    ws = FakeWS()
    run(m.connect(ws))
    run(m.handle(ws, ClientMessage(action="join", name="dev", uid="u1")))
    assert any("session is full" in e for e in ws.errors())
    assert ws.joined_name() is None


def test_disconnect_releases_throttle_state():
    """A socket's buckets + notice must go with it — dead ws objects
    should not linger in the limiter maps."""
    m = ws_mod.Meeting("s1", FakeStore())
    ws = FakeWS()
    run(m.connect(ws))
    m._msg_rl.allow(ws)
    m._expensive_rl.allow(ws)
    m._rl_notice[ws] = 1.0
    run(m.disconnect(ws))
    assert ws not in m._msg_rl._buckets
    assert ws not in m._expensive_rl._buckets
    assert ws not in m._rl_notice


# --------------------------- wire level ----------------------------

def test_oversize_frame_closes_1009(client):
    sid = client.post("/api/sessions").json()["session_id"]
    with client.websocket_connect(f"/ws/{sid}") as ws:
        ws.send_text("x" * (main_mod._MAX_WS_FRAME + 1))
        with pytest.raises(WebSocketDisconnect) as e:
            ws.receive_text()
        assert e.value.code == 1009


def test_bad_frame_streak_closes_4400(client):
    sid = client.post("/api/sessions").json()["session_id"]
    with client.websocket_connect(f"/ws/{sid}") as ws:
        for _ in range(main_mod._MAX_BAD_FRAMES - 1):
            ws.send_text("not json")
            assert "Bad message" in ws.receive_json()["message"]
        ws.send_text("not json")  # one past the limit — close, no echo
        with pytest.raises(WebSocketDisconnect) as e:
            ws.receive_text()
        assert e.value.code == 4400


def test_valid_frame_resets_bad_streak(client):
    sid = client.post("/api/sessions").json()["session_id"]
    with client.websocket_connect(f"/ws/{sid}") as ws:
        for _ in range(3):
            ws.send_text("not json")
            ws.receive_text()  # error echo
            ws.send_text('{"action": "bogus"}')  # valid frame, streak 0
            assert "Unknown action" in ws.receive_json()["message"]
        for _ in range(main_mod._MAX_BAD_FRAMES - 1):
            ws.send_text("not json")
            ws.receive_text()
        ws.send_text("not json")
        with pytest.raises(WebSocketDisconnect):
            ws.receive_text()


# ---------------------- global ceilings (PP-48) ----------------------
# Per-IP/per-socket buckets stop ONE loud source — a distributed flood
# (N IPs, N buckets) only these global caps can bound.

def test_global_room_cap_refuses_create(client, monkeypatch):
    from app.main import rooms

    monkeypatch.setenv("MAX_ROOMS", str(len(rooms._rooms)))
    r = client.post("/api/sessions")
    assert r.status_code == 429
    assert "capacity" in r.json()["detail"]


def test_global_room_cap_zero_disables(client, monkeypatch):
    monkeypatch.setenv("MAX_ROOMS", "0")
    assert client.post("/api/sessions").status_code == 200


def test_idle_room_evicts_before_cap_refuses(client, monkeypatch):
    """The cap must count LIVE rooms — an idle past-TTL room has to
    free its slot before create refuses."""
    import time

    from app.main import rooms

    sid = client.post("/api/sessions").json()["session_id"]
    rooms._rooms[sid]._last_active = time.time() - 90000  # past TTL
    monkeypatch.setenv("ROOM_TTL_HOURS", "1")
    monkeypatch.setenv("MAX_ROOMS", str(len(rooms._rooms)))
    # cap == current count, but the stale room evicts → create fits
    assert client.post("/api/sessions").status_code == 200


def test_global_socket_cap_closes_newcomer_4431(client, monkeypatch):
    monkeypatch.setenv("MAX_TOTAL_SOCKETS", "1")
    sid = client.post("/api/sessions").json()["session_id"]
    with client.websocket_connect(f"/ws/{sid}"):
        # first socket holds the one global slot — the next is refused
        with client.websocket_connect(f"/ws/{sid}") as second:
            with pytest.raises(WebSocketDisconnect) as e:
                second.receive_text()
            assert e.value.code == 4431


def test_sockets_full_counts_across_rooms(monkeypatch):
    """The ceiling is global — sockets spread over many rooms still
    total against it."""
    mgr = ws_mod.RoomManager(FakeStore())
    r1 = mgr.create()
    r2 = mgr.create()
    run(r1.connect(FakeWS()))
    run(r2.connect(FakeWS()))
    run(r2.connect(FakeWS()))
    assert mgr.total_sockets() == 3
    monkeypatch.setenv("MAX_TOTAL_SOCKETS", "3")
    assert mgr.sockets_full()
    monkeypatch.setenv("MAX_TOTAL_SOCKETS", "4")
    assert not mgr.sockets_full()
    monkeypatch.setenv("MAX_TOTAL_SOCKETS", "0")
    assert not mgr.sockets_full()  # disabled
