"""Room snapshots: serialize, restore, drop, TTL-skip, corrupt-skip.

The debounced _persist_later task is timing-dependent and stays
untouched here — these exercise _snapshot_payload + RoomManager.load
directly, which is where the real fidelity lives.
"""
import asyncio
import json
import os
import time

from app import persist
from app.ws import RoomManager
from conftest import (
    FakeStore, FakeWS, admit_all, drain, join_as, msg, run, setup_round,
    stage,
)


def _tmp(monkeypatch, tmp_path):
    monkeypatch.setenv("PERSIST_DIR", str(tmp_path))
    return str(tmp_path)


def _reload() -> RoomManager:
    mgr = RoomManager(FakeStore())
    mgr.load()
    return mgr


def test_roundtrip_restores_meeting(meeting, tmp_path, monkeypatch):
    _tmp(monkeypatch, tmp_path)

    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        dev = await join_as(meeting, "dev", uid="u2")
        await admit_all(meeting, boss)
        await stage(meeting, boss, "SCRUM-1")
        rnd = await setup_round(meeting, boss)
        await meeting.handle(dev, msg("vote", value=5))
        meeting._settled_changes.add(("SCRUM-1", "summary"))
        persist.save("sess1", meeting._snapshot_payload())
        return rnd

    run(t())
    room = _reload().get("sess1")
    assert room is not None
    assert room.state.session_id == "sess1"
    assert [p.name for p in room.state.participants] == ["boss", "dev"]
    assert [t.key for t in room.state.tickets] == ["SCRUM-1"]
    r = room.state.rounds["SCRUM-1"]
    assert r.votes == {"dev": 5}
    # _rounds rebuilt and aliased into state — mutations still broadcast
    rnd = room._rounds["SCRUM-1"]
    assert rnd.ticket.key == "SCRUM-1"
    assert rnd.state is room.state.rounds["SCRUM-1"]
    assert room._known_uids == {"u1", "u2"}
    assert room._attendance == {"boss", "dev"}
    assert room._settled_changes == {("SCRUM-1", "summary")}
    # reconnect tokens restored — a returning browser reattaches to
    # its old row instead of colliding into a boss2 duplicate
    assert room.state.participants[0].uid == "u1"
    # dead sockets' pending queue doesn't come back
    assert room.state.pending == []


def test_rejoined_browser_reattaches_with_role(
    meeting, tmp_path, monkeypatch
):
    """The edge that made participant_uids necessary: without the uid
    the reattach branch can't fire and _admit renames you boss2."""
    _tmp(monkeypatch, tmp_path)

    async def t():
        await join_as(meeting, "boss", uid="u1", sm=True)
        persist.save("sess1", meeting._snapshot_payload())

    run(t())
    room = _reload().get("sess1")
    assert room is not None

    async def t2():
        ws = FakeWS()
        await room.connect(ws)
        await room.handle(
            ws,
            msg("join", name="boss", uid="u1", is_scrum_master=True),
        )
        return ws

    ws = run(t2())
    assert ws.joined_name() == "boss"
    roster = [p.name for p in room.state.participants]
    assert roster == ["boss"]  # one row — no boss2 duplicate
    assert room.state.participants[0].is_scrum_master


def test_no_live_sockets_keeps_last_live_snapshot(
    meeting, tmp_path, monkeypatch
):
    """Teardown edge: disconnects strip rosters/votes — a save fired
    with zero connections must not overwrite the live-era snapshot."""
    d = _tmp(monkeypatch, tmp_path)

    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        persist.save("sess1", meeting._snapshot_payload())
        # deploy teardown: the socket's disconnect() strips the roster —
        # in-memory state is now empty, exactly what a naive save would
        # capture over the good snapshot
        await meeting.disconnect(boss)
        assert meeting.state.participants == []
        await meeting._persist_later()

    run(t())
    # the file on disk is still the live-era one — participants intact
    _, snap = persist.read_all()[0]
    assert len(snap["state"]["participants"]) == 1
    assert os.path.exists(os.path.join(d, "sess1.json"))


def test_round_outliving_removed_ticket_rehydrates(
    meeting, tmp_path, monkeypatch
):
    _tmp(monkeypatch, tmp_path)

    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        await setup_round(meeting, boss)
        await meeting.handle(boss, msg("close"))
        # remove drops the bucket row but keeps the closed round —
        # its Ticket must come back from round_tickets, not the bucket
        await meeting.handle(boss, msg("remove", key="SCRUM-1"))
        persist.save("sess1", meeting._snapshot_payload())

    run(t())
    room = _reload().get("sess1")
    assert room.state.tickets == []
    assert room._rounds["SCRUM-1"].ticket.key == "SCRUM-1"


def test_stale_snapshot_skipped_and_dropped(
    meeting, tmp_path, monkeypatch
):
    d = _tmp(monkeypatch, tmp_path)
    payload = meeting._snapshot_payload()
    payload["last_active"] = 0  # ancient — past ROOM_TTL_HOURS
    persist.save("sess1", payload)
    mgr = _reload()
    assert mgr.get("sess1") is None
    assert not os.path.exists(os.path.join(d, "sess1.json"))


def test_corrupt_snapshot_skips_without_crashing(tmp_path, monkeypatch):
    d = _tmp(monkeypatch, tmp_path)
    with open(os.path.join(d, "dead.json"), "w") as f:
        f.write("{not json")
    mgr = _reload()
    assert mgr.get("dead") is None


def test_drop_removes_file(meeting, tmp_path, monkeypatch):
    d = _tmp(monkeypatch, tmp_path)
    persist.save("sess1", meeting._snapshot_payload())
    assert os.path.exists(os.path.join(d, "sess1.json"))
    persist.drop("sess1")
    assert not os.path.exists(os.path.join(d, "sess1.json"))


def test_empty_dir_disables_persistence(meeting, monkeypatch):
    monkeypatch.setenv("PERSIST_DIR", "")
    persist.save("sess1", meeting._snapshot_payload())  # no-op, no dir
    assert persist.read_all() == []
    persist.drop("sess1")  # silently fine


def test_ended_session_removes_snapshot(meeting, tmp_path, monkeypatch):
    _tmp(monkeypatch, tmp_path)

    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        persist.save("sess1", meeting._snapshot_payload())
        await meeting.handle(boss, msg("end_session"))
        assert persist.read_all() == []

    run(t())


def test_payload_omits_uids_from_participants(meeting):
    """Participants serialize uid-free — a snapshot must not leak the
    per-tab identity token that guards reconnects."""
    async def t():
        await join_as(meeting, "boss", uid="u1", sm=True)

    run(t())
    dump = meeting._snapshot_payload()["state"]
    assert all("uid" not in p for p in dump["participants"])


def test_analyzing_flag_does_not_survive_restart(
    meeting, tmp_path, monkeypatch
):
    """A snapshot taken mid-analysis would boot showing a thinking cue
    forever — no task resumes the turn, so load clears the lie."""
    _tmp(monkeypatch, tmp_path)

    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        await stage(meeting, boss, "SCRUM-1")
        rnd = await setup_round(meeting, boss)
        rnd.state.analyzing = True
        persist.save("sess1", meeting._snapshot_payload())

    run(t())
    room = _reload().get("sess1")
    assert room.state.rounds["SCRUM-1"].analyzing is False


def test_armed_timer_rearms_after_restart(meeting, tmp_path, monkeypatch):
    """A snapshot carrying a live deadline re-arms its sleeper on the
    first connect — a restart must not silently drop the timebox."""
    _tmp(monkeypatch, tmp_path)

    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        rnd = await setup_round(meeting, boss)
        rnd.state.timer_ends_at = time.time() + 0.1
        persist.save("sess1", meeting._snapshot_payload())

    run(t())
    room = _reload().get("sess1")
    assert room is not None

    async def t2():
        await room.connect(FakeWS())  # _resume_timers re-arms here
        assert "SCRUM-1" in room._armed_timers
        await drain(room)
        rnd = room._rounds["SCRUM-1"]
        assert rnd.state.timer_ends_at is None
        assert "ok" in rnd.state.agent_log  # the nudge still fired

    run(t2())


def test_expired_timer_clears_on_reconnect_without_nudging(
    meeting, tmp_path, monkeypatch
):
    """A deadline that passed while the process was down clears
    silently on connect — a 'time's up' hours late is noise."""
    _tmp(monkeypatch, tmp_path)

    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        rnd = await setup_round(meeting, boss)
        rnd.state.timer_ends_at = time.time() - 60  # died while down
        persist.save("sess1", meeting._snapshot_payload())

    run(t())
    room = _reload().get("sess1")
    assert room is not None

    async def t2():
        await room.connect(FakeWS())
        await drain(room)
        rnd = room._rounds["SCRUM-1"]
        assert rnd.state.timer_ends_at is None
        assert "ok" not in rnd.state.agent_log
        assert "SCRUM-1" not in room._armed_timers

    run(t2())
