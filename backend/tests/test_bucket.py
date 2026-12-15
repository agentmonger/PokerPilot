"""Ticket pool: search staging, add-to-bucket, pick/pause/resume,
close, remove, clear."""
from app.models import SessionPhase
from conftest import admit_all, drain, join_as, msg, run, stage


async def _sm(meeting):
    return await join_as(meeting, "boss", uid="u1", sm=True)


def test_search_stages_results_for_sm_only(meeting):
    async def t():
        boss = await _sm(meeting)
        dev = await join_as(meeting, "dev", uid="u2")
        await admit_all(meeting, boss)
        boss.clear()
        dev.clear()
        await meeting.handle(boss, msg("search", text="project = SCRUM"))
        await drain(meeting)  # fetch runs in a task now
        # hits land in a private event on the SM's socket — never in
        # state.tickets, and nothing extra reaches the other sockets
        res = boss.msgs("search_results")
        assert len(res) == 1
        assert [t["key"] for t in res[0]["tickets"]] == [
            f"SCRUM-{i}" for i in range(1, 6)
        ]
        assert meeting.state.tickets == []
        assert dev.msgs("search_results") == []
        # the state push (last_query) still reaches dev — with the
        # bucket untouched
        assert all(
            not m.get("state") or not m["state"]["tickets"]
            for m in dev.msgs("state")
        )

    run(t())


def test_add_ticket_promotes_result_to_bucket(meeting):
    async def t():
        boss = await _sm(meeting)
        await meeting.handle(boss, msg("search", text="project = SCRUM"))
        await drain(meeting)  # fetch runs in a task now
        await meeting.handle(boss, msg("add_ticket", key="SCRUM-2"))
        assert [t.key for t in meeting.state.tickets] == ["SCRUM-2"]

    run(t())


def test_add_ticket_dedupes_and_caches_results(meeting):
    async def t():
        boss = await _sm(meeting)
        await meeting.handle(boss, msg("search", text="project = SCRUM"))
        await drain(meeting)  # fetch runs in a task now
        await meeting.handle(boss, msg("add_ticket", key="SCRUM-1"))
        await meeting.handle(boss, msg("add_ticket", key="SCRUM-1"))
        assert len(meeting.state.tickets) == 1
        # a newer search replaces the visible list — a result from the
        # earlier one is still addable (the staged map accumulates)
        await meeting.handle(boss, msg("search", text="status = Done"))
        await drain(meeting)
        await meeting.handle(boss, msg("add_ticket", key="SCRUM-3"))
        assert {t.key for t in meeting.state.tickets} == {
            "SCRUM-1",
            "SCRUM-3",
        }

    run(t())


def test_add_ticket_unknown_key_rejected(meeting):
    async def t():
        boss = await _sm(meeting)
        await meeting.handle(boss, msg("search", text="project = SCRUM"))
        await drain(meeting)  # fetch runs in a task now
        boss.clear()
        await meeting.handle(boss, msg("add_ticket", key="NOPE-9"))
        assert boss.errors()
        assert meeting.state.tickets == []

    run(t())


def test_voter_cannot_search_or_add(meeting):
    async def t():
        boss = await _sm(meeting)
        dev = await join_as(meeting, "dev", uid="u2")
        await admit_all(meeting, boss)
        dev.clear()
        await meeting.handle(dev, msg("search", text="project = SCRUM"))
        assert dev.errors()
        assert dev.msgs("search_results") == []
        assert not meeting._results
        dev.clear()
        await meeting.handle(dev, msg("add_ticket", key="SCRUM-1"))
        assert dev.errors()
        assert not meeting.state.tickets

    run(t())


def test_pick_opens_round_and_sets_active(meeting):
    async def t():
        boss = await _sm(meeting)
        await stage(meeting, boss, "SCRUM-1")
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
        await stage(meeting, boss, "SCRUM-1", "SCRUM-2")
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
        await stage(meeting, boss, "SCRUM-1", "SCRUM-2")
        await meeting.handle(boss, msg("pick", key="SCRUM-1"))
        await meeting.handle(boss, msg("pick", key="SCRUM-2"))
        await meeting.handle(boss, msg("pick", key="SCRUM-1"))
        assert meeting.state.active_ticket == "SCRUM-1"
        assert not meeting._rounds["SCRUM-1"].state.closed

    run(t())


def test_committed_round_cannot_be_picked(meeting):
    async def t():
        boss = await _sm(meeting)
        await stage(meeting, boss, "SCRUM-1")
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
        await stage(meeting, boss, "SCRUM-1")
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
        await stage(meeting, boss, "SCRUM-1")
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
        await stage(meeting, boss, "SCRUM-1")
        await meeting.handle(boss, msg("pick", key="SCRUM-1"))
        await meeting.handle(boss, msg("close"))
        await meeting.handle(boss, msg("remove", key="SCRUM-1"))
        assert not any(t.key == "SCRUM-1" for t in meeting.state.tickets)
        assert "SCRUM-1" in meeting._rounds

    run(t())


def test_clear_blocked_while_round_open(meeting):
    async def t():
        boss = await _sm(meeting)
        await stage(meeting, boss, "SCRUM-1")
        await meeting.handle(boss, msg("pick", key="SCRUM-1"))
        boss.clear()
        await meeting.handle(boss, msg("clear"))
        assert boss.errors()
        assert meeting.state.tickets

    run(t())


def test_clear_empties_bucket_when_idle(meeting):
    async def t():
        boss = await _sm(meeting)
        await stage(meeting, boss, "SCRUM-1")
        await meeting.handle(boss, msg("clear"))
        assert meeting.state.tickets == []

    run(t())


def test_voter_cannot_pick_or_remove(meeting):
    async def t():
        boss = await _sm(meeting)
        dev = await join_as(meeting, "dev", uid="u2")
        await admit_all(meeting, boss)
        await stage(meeting, boss, "SCRUM-1")
        dev.clear()
        await meeting.handle(dev, msg("pick", key="SCRUM-1"))
        await meeting.handle(dev, msg("remove", key="SCRUM-1"))
        assert dev.errors()
        assert meeting.state.active_ticket is None
        assert any(t.key == "SCRUM-1" for t in meeting.state.tickets)

    run(t())
