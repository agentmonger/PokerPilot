"""Role management: delegation offer/accept/decline, claim_sm, kick."""
from conftest import (
    FakeWS, admit_all, join_as, msg, names, participant, run,
)


async def _three(meeting):
    boss = await join_as(meeting, "boss", uid="u1", sm=True)
    dev = await join_as(meeting, "dev", uid="u2")
    sam = await join_as(meeting, "sam", uid="u3")
    await admit_all(meeting, boss)
    return boss, dev, sam


def test_delegate_sets_offer(meeting):
    async def t():
        boss, dev, sam = await _three(meeting)
        await meeting.handle(boss, msg("delegate", name="dev"))
        assert meeting.state.delegate_offer == "dev"

    run(t())


def test_wrong_person_cannot_accept_offer(meeting):
    async def t():
        boss, dev, sam = await _three(meeting)
        await meeting.handle(boss, msg("delegate", name="dev"))
        sam.clear()
        await meeting.handle(sam, msg("accept_delegate"))
        assert sam.errors()
        assert participant(meeting, "boss").is_scrum_master

    run(t())


def test_decline_clears_offer(meeting):
    async def t():
        boss, dev, sam = await _three(meeting)
        await meeting.handle(boss, msg("delegate", name="dev"))
        await meeting.handle(dev, msg("decline_delegate"))
        assert meeting.state.delegate_offer is None
        assert participant(meeting, "dev") and not participant(meeting, "dev").is_scrum_master

    run(t())


def test_accept_transfers_sm_and_demotes_others(meeting):
    async def t():
        boss, dev, sam = await _three(meeting)
        await meeting.handle(boss, msg("delegate", name="dev"))
        await meeting.handle(dev, msg("accept_delegate"))
        sms = [p.name for p in meeting.state.participants if p.is_scrum_master]
        assert sms == ["dev"]  # single-SM invariant

    run(t())


def test_claim_denied_while_sm_exists(meeting):
    async def t():
        boss, dev, sam = await _three(meeting)
        dev.clear()
        await meeting.handle(dev, msg("claim_sm"))
        assert dev.errors()
        assert not participant(meeting, "dev").is_scrum_master

    run(t())


def test_claim_sm_when_leaderless(meeting):
    async def t():
        boss, dev, sam = await _three(meeting)
        await meeting.disconnect(boss)
        await meeting.handle(dev, msg("claim_sm"))
        assert participant(meeting, "dev").is_scrum_master

    run(t())


def test_kick_removes_and_closes_socket(meeting):
    async def t():
        boss, dev, sam = await _three(meeting)
        await meeting.handle(boss, msg("kick", name="dev"))
        assert "dev" not in names(meeting)
        assert dev.closed == 4403

    run(t())


def test_kick_drops_votes(meeting):
    async def t():
        boss, dev, sam = await _three(meeting)
        await meeting.handle(boss, msg("search", text="x"))
        await meeting.handle(boss, msg("pick", key="SCRUM-1"))
        await meeting.handle(boss, msg("estimate"))
        await meeting.handle(dev, msg("vote", value=5))
        assert meeting._rounds["SCRUM-1"].state.votes
        await meeting.handle(boss, msg("kick", name="dev"))
        assert "dev" not in meeting._rounds["SCRUM-1"].state.votes

    run(t())


def test_voter_cannot_kick(meeting):
    async def t():
        boss, dev, sam = await _three(meeting)
        dev.clear()
        await meeting.handle(dev, msg("kick", name="sam"))
        assert dev.errors()
        assert "sam" in names(meeting)

    run(t())


def test_cannot_kick_self_or_sm(meeting):
    async def t():
        boss, dev, sam = await _three(meeting)
        boss.clear()
        await meeting.handle(boss, msg("kick", name="boss"))
        assert "boss" in names(meeting)

    run(t())


def test_ex_sm_cannot_claim_after_demotion(meeting):
    async def t():
        boss, dev, sam = await _three(meeting)
        await meeting.handle(boss, msg("delegate", name="dev"))
        await meeting.handle(dev, msg("accept_delegate"))
        boss.clear()
        await meeting.handle(boss, msg("claim_sm"))
        assert boss.errors()

    run(t())


def test_stale_socket_disconnect_keeps_live_participant(meeting):
    """If 'dev' is live on a newer socket, the old socket's disconnect
    must not evict them from the roster."""
    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        dev1 = await join_as(meeting, "dev", uid="u2")
        await admit_all(meeting, boss)
        dev2 = await join_as(meeting, "dev", uid="u2")  # reattached socket
        await meeting.disconnect(dev1)  # old socket finally closes
        assert "dev" in names(meeting)

    run(t())
