"""Join gating: SM approval, uid reattach, name-collision suffixing."""
from conftest import (
    admit_all, join_as, msg, names, participant, run,
)


def test_creator_joins_as_sm_directly(meeting):
    async def t():
        ws = await join_as(meeting, "boss", uid="u1", sm=True)
        p = participant(meeting, "boss")
        assert p and p.is_scrum_master
        assert ws.joined_name() == "boss"

    run(t())


def test_joiner_queued_when_sm_present(meeting):
    async def t():
        await join_as(meeting, "boss", uid="u1", sm=True)
        dev = await join_as(meeting, "dev", uid="u2")
        assert "dev" not in names(meeting)
        assert meeting.state.pending == ["dev"]
        assert dev.joined_name() is None

    run(t())


def test_approve_join_admits_as_voter(meeting):
    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        dev = await join_as(meeting, "dev", uid="u2")
        await meeting.handle(boss, msg("approve_join", name="dev"))
        p = participant(meeting, "dev")
        assert p and not p.is_scrum_master
        assert dev.joined_name() == "dev"
        assert meeting.state.pending == []

    run(t())


def test_deny_join_rejects(meeting):
    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        dev = await join_as(meeting, "dev", uid="u2")
        await meeting.handle(boss, msg("deny_join", name="dev"))
        assert "dev" not in names(meeting)
        assert meeting.state.pending == []
        assert dev.closed == 4403 or dev.errors()

    run(t())


def test_join_flag_ignored_when_sm_exists(meeting):
    """A crafted is_scrum_master=true on an invite join can't hijack SM."""
    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        dev = await join_as(meeting, "dev", uid="u2", sm=True)
        await admit_all(meeting, boss)
        p = participant(meeting, "dev")
        assert p and not p.is_scrum_master

    run(t())


def test_name_collision_gets_suffix(meeting):
    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        await join_as(meeting, "dev", uid="u2")
        await join_as(meeting, "dev", uid="u3")
        await admit_all(meeting, boss)
        assert names(meeting) == ["boss", "dev", "dev2"]

    run(t())


def test_uid_reattach_keeps_identity_no_suffix(meeting):
    """Same tab rejoining (same uid) is a reconnect, not a stranger."""
    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        await join_as(meeting, "dev", uid="u2")
        await admit_all(meeting, boss)
        # dev's tab reconnects while dev is still listed
        ws2 = await join_as(meeting, "dev", uid="u2")
        assert ws2.joined_name() == "dev"
        assert names(meeting).count("dev") == 1

    run(t())


def test_known_uid_bypasses_queue_after_disconnect(meeting):
    """An approved identity refreshing skips re-approval."""
    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        dev = await join_as(meeting, "dev", uid="u2")
        await admit_all(meeting, boss)
        await meeting.disconnect(dev)
        assert "dev" not in names(meeting)
        # same uid rejoins — straight in, nothing queued
        dev2 = await join_as(meeting, "dev", uid="u2")
        assert dev2.joined_name() == "dev"
        assert meeting.state.pending == []
        assert "dev" in names(meeting)

    run(t())


def test_pending_socket_disconnect_cleans_queue(meeting):
    async def t():
        await join_as(meeting, "boss", uid="u1", sm=True)
        dev = await join_as(meeting, "dev", uid="u2")
        assert meeting.state.pending == ["dev"]
        await meeting.disconnect(dev)
        assert meeting.state.pending == []

    run(t())


def test_leaderless_session_admits_directly(meeting):
    """No SM in the roster — a joiner gets in without a gate."""
    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        await meeting.disconnect(boss)
        dev = await join_as(meeting, "dev", uid="u2")
        assert dev.joined_name() == "dev"
        assert meeting.state.pending == []

    run(t())


def test_pending_socket_cannot_vote_or_chat(meeting):
    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        await meeting.handle(boss, msg("search", text="x"))
        await meeting.handle(boss, msg("pick", key="SCRUM-1"))
        dev = await join_as(meeting, "dev", uid="u2")  # pending, not admitted
        dev.clear()
        await meeting.handle(dev, msg("vote", value=5))
        await meeting.handle(dev, msg("chat", text="hi"))
        assert not meeting._rounds["SCRUM-1"].state.votes
        # chat either errors or is dropped — never lands in the log
        assert all("hi" not in m.get("message", "") for m in dev.sent)

    run(t())


def test_member_rename_via_queue_preserves_seat_until_admit(meeting):
    """Regression: the roster drop must happen in _admit, not at queue
    time — a denied rename must not orphan the original participant."""
    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        dev = await join_as(meeting, "dev", uid="u2")
        await admit_all(meeting, boss)
        # a new identity tries to take dev's name — queued
        stranger = await join_as(meeting, "dev", uid="u3")
        assert meeting.state.pending == ["dev"]
        # original dev still seated while the request waits
        assert "dev" in names(meeting)
        await meeting.handle(boss, msg("deny_join", name="dev"))
        assert "dev" in names(meeting)
        assert stranger.errors() or stranger.closed

    run(t())
