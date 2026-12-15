"""Voting + phase machine: vote guards, deterministic reveal,
propose/approve/adjust/commit, whispers, chat."""
from app.models import SessionPhase
from conftest import (
    FakeWS, admit_all, join_as, msg, names, participant, run,
    setup_round, stage,
)


async def _round3(meeting, key="SCRUM-1"):
    """SM + two voters, round open."""
    boss = await join_as(meeting, "boss", uid="u1", sm=True)
    dev = await join_as(meeting, "dev", uid="u2")
    sam = await join_as(meeting, "sam", uid="u3")
    await admit_all(meeting, boss)
    rnd = await setup_round(meeting, boss, key)
    return boss, dev, sam, rnd


def test_voter_vote_acknowledged_pending(meeting):
    async def t():
        boss, dev, sam, rnd = await _round3(meeting)
        dev.clear()
        await meeting.handle(dev, msg("vote", value=5))
        assert rnd.state.votes.get("dev") == 5
        # not all in — no reveal yet
        assert rnd.state.phase == SessionPhase.VOTING

    run(t())


def test_sm_cannot_vote(meeting):
    async def t():
        boss, dev, sam, rnd = await _round3(meeting)
        boss.clear()
        await meeting.handle(boss, msg("vote", value=5))
        assert boss.errors()
        assert "boss" not in rnd.state.votes

    run(t())


def test_invalid_fibonacci_rejected(meeting):
    async def t():
        boss, dev, sam, rnd = await _round3(meeting)
        dev.clear()
        await meeting.handle(dev, msg("vote", value=4))
        assert dev.errors()
        assert "dev" not in rnd.state.votes

    run(t())


def test_all_votes_reveal_deterministically(meeting):
    """No LLM needed — full deck reveals with the real values."""
    async def t():
        boss, dev, sam, rnd = await _round3(meeting)
        await meeting.handle(dev, msg("vote", value=3))
        await meeting.handle(sam, msg("vote", value=8))
        assert rnd.state.phase == SessionPhase.REVEALED
        assert rnd.state.votes == {"dev": 3, "sam": 8}

    run(t())


def test_unjoined_socket_cannot_vote(meeting):
    async def t():
        boss, dev, sam, rnd = await _round3(meeting)
        anon = FakeWS()
        await meeting.connect(anon)
        await meeting.handle(anon, msg("vote", value=5))
        assert not rnd.state.votes

    run(t())


def test_propose_sets_phase(meeting):
    async def t():
        boss, dev, sam, rnd = await _round3(meeting)
        rnd.state.phase = SessionPhase.DISCUSSION
        rnd._apply_result({"proposed_points": 5})
        assert rnd.state.phase == SessionPhase.PROPOSED
        assert rnd.state.proposed_points == 5

    run(t())


def test_apply_result_commit_closes_round(meeting):
    async def t():
        boss, dev, sam, rnd = await _round3(meeting)
        committed = rnd._apply_result({"committed_points": 8})
        assert committed
        assert rnd.state.phase == SessionPhase.COMMITTED
        assert rnd.state.committed
        assert rnd.state.proposed_points == 8

    run(t())


def test_agent_whisper_reaches_only_target(meeting):
    async def t():
        boss, dev, sam, rnd = await _round3(meeting)
        dev.clear(); sam.clear()
        await meeting._whisper("dev", "psst — your estimate looks off")
        assert dev.msgs("whisper")[0]["message"].startswith("psst")
        assert not sam.msgs("whisper")

    run(t())


def test_digit_chat_during_voting_becomes_vote(meeting):
    async def t():
        boss, dev, sam, rnd = await _round3(meeting)
        await meeting.handle(dev, msg("chat", text="5"))
        assert rnd.state.votes.get("dev") == 5

    run(t())


def test_close_unestimated_keeps_audit(meeting):
    async def t():
        boss, dev, sam, rnd = await _round3(meeting)
        await meeting.handle(boss, msg("close"))
        assert rnd.state.closed and not rnd.state.committed
        assert meeting.state.active_ticket is None
        # summary lists it as deliberately skipped
        assert "SCRUM-1" in meeting._rounds

    run(t())


def test_session_stats_count_preestimated_tickets(meeting):
    """Tickets that came in with SP belong in the accounting."""
    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        await stage(meeting, boss, "SCRUM-4", "SCRUM-5")
        keys = [t.key for t in meeting.state.tickets]
        # SCRUM-4/5 ship pre-estimated in FakeStore
        assert "SCRUM-4" in keys and "SCRUM-5" in keys
        preset = [
            t for t in meeting.state.tickets
            if t.story_points is not None
            and not meeting._rounds.get(t.key, None)
        ]
        assert len(preset) == 2

    run(t())


def test_revote_clears_votes_and_reopens_deck(meeting):
    """Spread didn't converge — SM wipes the deck on the same ticket."""
    async def t():
        boss, dev, sam, rnd = await _round3(meeting)
        await meeting.handle(dev, msg("vote", value=3))
        await meeting.handle(sam, msg("vote", value=8))
        assert rnd.state.phase == SessionPhase.REVEALED
        await meeting.handle(boss, msg("revote"))
        assert rnd.state.phase == SessionPhase.VOTING
        assert rnd.state.votes == {}
        assert rnd.state.proposed_points is None

    run(t())


def test_revote_clears_proposal_too(meeting):
    """A proposal the SM doesn't buy gets the same reset."""
    async def t():
        boss, dev, sam, rnd = await _round3(meeting)
        await meeting.handle(dev, msg("vote", value=3))
        await meeting.handle(sam, msg("vote", value=8))
        rnd.state.phase = SessionPhase.PROPOSED
        rnd.state.proposed_points = 5
        rnd.state.proposed_comment = "team agreed 5"
        await meeting.handle(boss, msg("revote"))
        assert rnd.state.phase == SessionPhase.VOTING
        assert rnd.state.proposed_points is None
        assert rnd.state.proposed_comment is None

    run(t())


def test_revote_sm_only(meeting):
    async def t():
        boss, dev, sam, rnd = await _round3(meeting)
        await meeting.handle(dev, msg("vote", value=3))
        dev.clear()
        await meeting.handle(dev, msg("revote"))
        assert dev.errors()
        assert rnd.state.votes == {"dev": 3}

    run(t())


def test_revote_noop_when_nothing_to_redo(meeting):
    """REFINING has no votes; COMMITTED already reached Jira — both
    ignore revote instead of corrupting the round."""
    async def t():
        boss, dev, sam, rnd = await _round3(meeting)
        rnd.state.phase = SessionPhase.REFINING
        boss.clear()
        await meeting.handle(boss, msg("revote"))
        assert rnd.state.phase == SessionPhase.REFINING
        assert boss.errors() == []
        rnd.state.phase = SessionPhase.COMMITTED
        rnd.state.committed = True
        await meeting.handle(boss, msg("revote"))
        assert rnd.state.phase == SessionPhase.COMMITTED

    run(t())


def test_revote_mid_voting_resets_partial_deck(meeting):
    """SM catches a miscast card before reveal — the partial deck
    resets without waiting for everyone."""
    async def t():
        boss, dev, sam, rnd = await _round3(meeting)
        await meeting.handle(dev, msg("vote", value=3))
        assert rnd.state.phase == SessionPhase.VOTING
        await meeting.handle(boss, msg("revote"))
        assert rnd.state.phase == SessionPhase.VOTING
        assert rnd.state.votes == {}
        await meeting.handle(dev, msg("vote", value=5))
        await meeting.handle(sam, msg("vote", value=5))
        assert rnd.state.phase == SessionPhase.REVEALED

    run(t())


def test_review_without_round_reports_error(meeting):
    """The modal waits on `reviewed` for its spinner — a refusal must
    come back as an error, not a silent no-op that strands it."""
    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        await admit_all(meeting, boss)
        boss.clear()
        await meeting.handle(boss, msg("review"))
        assert boss.errors()

    run(t())


def test_after_revote_deck_works_again(meeting):
    """The round resumes the phase machine — second deck reveals."""
    async def t():
        boss, dev, sam, rnd = await _round3(meeting)
        await meeting.handle(dev, msg("vote", value=3))
        await meeting.handle(sam, msg("vote", value=8))
        await meeting.handle(boss, msg("revote"))
        await meeting.handle(dev, msg("vote", value=5))
        await meeting.handle(sam, msg("vote", value=5))
        assert rnd.state.phase == SessionPhase.REVEALED
        assert rnd.state.votes == {"dev": 5, "sam": 5}

    run(t())
