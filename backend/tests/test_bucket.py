"""Ticket pool: search, pick/pause/resume, close, remove, clear."""
from app.models import SessionPhase
from conftest import (
    admit_all, join_as, msg, names, participant, run,
)


async def _sm(meeting):
    return await join_as(meeting, "boss", uid="u1", sm=True)


def test_search_adds_tickets_to_bucket(meeting):
    async def t():
        boss = await _sm(meeting)
        await meeting.handle(boss, msg("search", text="project = SCRUM"))
        assert [t.key for t in meeting.state.tickets] == [
            f"SCRUM-{i}" for i in range(1, 6)
        ]

    run(t())


def test_search_dedupes_existing_bucket(meeting):
    async def t():
        boss = await _sm(meeting)
        await meeting.handle(boss, msg("search", text="project = SCRUM"))
        await meeting.handle(boss, msg("search", text="project = SCRUM"))
        assert len(meeting.state.tickets) == 5

    run(t())


def test_voter_cannot_search(meeting):
    async def t():
        boss = await _sm(meeting)
        dev = await join_as(meeting, "dev", uid="u2")
        await admit_all(meeting, boss)
        dev.clear()
        await meeting.handle(dev, msg("search", text="project = SCRUM"))
        assert dev.errors()
        assert not meeting.state.tickets

    run(t())


def test_pick_opens_round_and_sets_active(meeting):
    async def t():
        boss = await _sm(meeting)
        await meeting.handle(boss, msg("search", text="x"))
        await meeting.handle(boss, msg("pick", key="SCRUM-1"))
        assert meeting.state.active_ticket == "SCRUM-1"
        # pick opens discussion — cards appear only on "estimate"
        assert (
            meeting._rounds["SCRUM-1"].state.phase
            == SessionPhase.REFINING
        )
        await meeting.handle(boss, msg("estimate"))
        assert (
            meeting._rounds["SCRUM-1"].state.phase
            == SessionPhase.VOTING
        )

    run(t())


def test_pick_second_ticket_pauses_first_round(meeting):
    async def t():
        boss = await _sm(meeting)
        await meeting.handle(boss, msg("search", text="x"))
        await meeting.handle(boss, msg("pick", key="SCRUM-1"))
        await meeting.handle(boss, msg("pick", key="SCRUM-2"))
        assert meeting.state.active_ticket == "SCRUM-2"
        r1 = meeting._rounds["SCRUM-1"]
        # paused, not destroyed: stays open (closed only via close/remove),
        # votes and phase survive for a later re-pick
        assert not r1.state.closed and not r1.state.committed
        assert r1.state.phase == SessionPhase.REFINING

    run(t())


def test_pick_back_resumes_paused_round(meeting):
    async def t():
        boss = await _sm(meeting)
        await meeting.handle(boss, msg("search", text="x"))
        await meeting.handle(boss, msg("pick", key="SCRUM-1"))
        await meeting.handle(boss, msg("pick", key="SCRUM-2"))
        await meeting.handle(boss, msg("pick", key="SCRUM-1"))
        assert meeting.state.active_ticket == "SCRUM-1"
        assert not meeting._rounds["SCRUM-1"].state.closed

    run(t())


def test_committed_round_cannot_be_picked(meeting):
    async def t():
        boss = await _sm(meeting)
        await meeting.handle(boss, msg("search", text="x"))
        await meeting.handle(boss, msg("pick", key="SCRUM-1"))
        meeting._rounds["SCRUM-1"].state.committed = True
        meeting._rounds["SCRUM-1"].state.closed = True
        meeting.state.active_ticket = None
        boss.clear()
        await meeting.handle(boss, msg("pick", key="SCRUM-1"))
        assert boss.errors()
        assert meeting.state.active_ticket != "SCRUM-1"

    run(t())


def test_uncommitted_closed_round_reopens(meeting):
    async def t():
        boss = await _sm(meeting)
        await meeting.handle(boss, msg("search", text="x"))
        await meeting.handle(boss, msg("pick", key="SCRUM-1"))
        await meeting.handle(boss, msg("close"))
        r = meeting._rounds["SCRUM-1"]
        assert r.state.closed and not r.state.committed
        await meeting.handle(boss, msg("pick", key="SCRUM-1"))
        assert not r.state.closed

    run(t())


def test_remove_open_round_closes_and_announces(meeting):
    async def t():
        boss = await _sm(meeting)
        await meeting.handle(boss, msg("search", text="x"))
        await meeting.handle(boss, msg("pick", key="SCRUM-1"))
        await meeting.handle(boss, msg("remove", key="SCRUM-1"))
        assert not any(t.key == "SCRUM-1" for t in meeting.state.tickets)
        assert meeting.state.active_ticket is None
        # audit survives — the round stays, closed uncommitted
        r = meeting._rounds["SCRUM-1"]
        assert r.state.closed and not r.state.committed
        assert any(
            "round is now closed" in line
            for line in meeting.state.agent_log
        )

    run(t())


def test_remove_closed_ticket_gone_but_round_kept(meeting):
    async def t():
        boss = await _sm(meeting)
        await meeting.handle(boss, msg("search", text="x"))
        await meeting.handle(boss, msg("pick", key="SCRUM-1"))
        await meeting.handle(boss, msg("close"))
        await meeting.handle(boss, msg("remove", key="SCRUM-1"))
        assert not any(t.key == "SCRUM-1" for t in meeting.state.tickets)
        assert "SCRUM-1" in meeting._rounds

    run(t())


def test_clear_blocked_while_round_open(meeting):
    async def t():
        boss = await _sm(meeting)
        await meeting.handle(boss, msg("search", text="x"))
        await meeting.handle(boss, msg("pick", key="SCRUM-1"))
        boss.clear()
        await meeting.handle(boss, msg("clear"))
        assert boss.errors()
        assert meeting.state.tickets

    run(t())


def test_clear_empties_bucket_when_idle(meeting):
    async def t():
        boss = await _sm(meeting)
        await meeting.handle(boss, msg("search", text="x"))
        await meeting.handle(boss, msg("clear"))
        assert meeting.state.tickets == []

    run(t())


def test_voter_cannot_pick_or_remove(meeting):
    async def t():
        boss = await _sm(meeting)
        dev = await join_as(meeting, "dev", uid="u2")
        await admit_all(meeting, boss)
        await meeting.handle(boss, msg("search", text="x"))
        dev.clear()
        await meeting.handle(dev, msg("pick", key="SCRUM-1"))
        await meeting.handle(dev, msg("remove", key="SCRUM-1"))
        assert dev.errors()
        assert meeting.state.active_ticket is None
        assert any(t.key == "SCRUM-1" for t in meeting.state.tickets)

    run(t())
