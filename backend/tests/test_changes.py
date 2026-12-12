"""Proposed ticket changes: the agent queues field edits, the SM
approves each one — nothing reaches Jira without an Apply click."""
from app.models import SessionPhase, TicketChange
from conftest import (
    admit_all, join_as, msg, participant, run, setup_round,
)


def _change(**kw):
    base = dict(
        id="chg00001",
        ticket_key="SCRUM-1",
        field="description",
        value="New description text",
        reason="team flagged incomplete description",
    )
    base.update(kw)
    return TicketChange(**base)


async def _sm(meeting):
    return await join_as(meeting, "boss", uid="u1", sm=True)


def test_ingest_moves_suggestion_into_state(meeting):
    """Agent result carrying suggested_changes lands in state."""
    async def t():
        boss = await _sm(meeting)
        rnd = await setup_round(meeting, boss)
        meeting._ingest_changes(
            {"suggested_changes": [_change().model_dump()]}
        )
        assert len(meeting.state.proposed_changes) == 1
        assert meeting.state.proposed_changes[0].field == "description"

    run(t())


def test_ingest_dedupes_by_id(meeting):
    async def t():
        boss = await _sm(meeting)
        await setup_round(meeting, boss)
        c = _change().model_dump()
        meeting._ingest_changes({"suggested_changes": [c]})
        meeting._ingest_changes({"suggested_changes": [c]})
        assert len(meeting.state.proposed_changes) == 1

    run(t())


def test_approve_change_writes_to_store(meeting):
    async def t():
        boss = await _sm(meeting)
        await setup_round(meeting, boss)
        meeting._ingest_changes(
            {"suggested_changes": [_change(id="abc123").model_dump()]}
        )
        await meeting.handle(boss, msg("approve_change", key="abc123"))
        store = meeting._store
        assert store.field_updates == [
            ("SCRUM-1", "description", "New description text")
        ]
        assert meeting.state.proposed_changes == []

    run(t())


def test_reject_change_drops_without_write(meeting):
    async def t():
        boss = await _sm(meeting)
        await setup_round(meeting, boss)
        meeting._ingest_changes(
            {"suggested_changes": [_change(id="abc123").model_dump()]}
        )
        await meeting.handle(boss, msg("reject_change", key="abc123"))
        assert meeting._store.field_updates == []
        assert meeting.state.proposed_changes == []

    run(t())


def test_voter_cannot_approve_change(meeting):
    async def t():
        boss = await _sm(meeting)
        dev = await join_as(meeting, "dev", uid="u2")
        await admit_all(meeting, boss)
        await setup_round(meeting, boss)
        meeting._ingest_changes(
            {"suggested_changes": [_change(id="abc123").model_dump()]}
        )
        dev.clear()
        await meeting.handle(dev, msg("approve_change", key="abc123"))
        assert dev.errors()
        assert meeting._store.field_updates == []
        assert len(meeting.state.proposed_changes) == 1

    run(t())


def test_unknown_change_id_errors(meeting):
    async def t():
        boss = await _sm(meeting)
        await setup_round(meeting, boss)
        boss.clear()
        await meeting.handle(boss, msg("approve_change", key="nope"))
        assert boss.errors()

    run(t())


def test_propose_result_carries_comment_draft(meeting):
    """The agent's comment draft reaches the round state so the SM can
    review what will be posted before approving."""
    async def t():
        boss = await _sm(meeting)
        rnd = await setup_round(meeting, boss)
        rnd._apply_result(
            {
                "proposed_points": 5,
                "proposed_comment": "Votes 3/5/8 — settled on 5.",
            }
        )
        assert rnd.state.proposed_points == 5
        assert rnd.state.proposed_comment == "Votes 3/5/8 — settled on 5."

    run(t())


def test_approve_syncs_in_memory_ticket(meeting):
    """After Apply, the ticket the agent reads must reflect the write —
    otherwise it sees the stale field and re-suggests the same edit."""
    async def t():
        boss = await _sm(meeting)
        rnd = await setup_round(meeting, boss)
        meeting._ingest_changes(
            {"suggested_changes": [_change(id="abc123").model_dump()]}
        )
        await meeting.handle(boss, msg("approve_change", key="abc123"))
        ticket = rnd.ticket
        assert ticket.description == "New description text"
        in_bucket = next(
            t for t in meeting.state.tickets if t.key == "SCRUM-1"
        )
        assert in_bucket.description == "New description text"

    run(t())


def test_field_alias_maps_title_to_summary():
    """Users (and the model) say "title" — the tool must normalize it
    to Jira's 'summary' instead of bouncing a legitimate request."""
    from app.agent.tools import suggest_ticket_change
    from app.models import Ticket

    cmd = suggest_ticket_change.func(
        field="title",
        value="Create report page",
        reason="dev asked",
        state={"ticket": Ticket(key="SCRUM-1", summary="x")},
        tool_call_id="t1",
    )
    queued = cmd.update["suggested_changes"]
    assert queued[0]["field"] == "summary"


def test_approve_change_writes_sm_edited_value(meeting):
    """The SM can rewrite the proposed value in the review modal —
    the edited text is what reaches Jira, not the agent's draft."""
    async def t():
        boss = await _sm(meeting)
        rnd = await setup_round(meeting, boss)
        meeting._ingest_changes(
            {"suggested_changes": [_change(id="abc123").model_dump()]}
        )
        await meeting.handle(
            boss,
            msg(
                "approve_change",
                key="abc123",
                text="SM corrected the description",
            ),
        )
        assert meeting._store.field_updates == [
            ("SCRUM-1", "description", "SM corrected the description")
        ]
        assert rnd.ticket.description == "SM corrected the description"

    run(t())


def test_approve_passes_sm_finalized_comment_to_agent(meeting):
    """An SM-edited comment rides the approve action into the agent's
    turn text so commit_estimate posts exactly what was reviewed."""
    async def t():
        boss = await _sm(meeting)
        rnd = await setup_round(meeting, boss)
        rnd.state.phase = SessionPhase.PROPOSED
        rnd.state.proposed_points = 5
        await meeting.handle(
            boss, msg("approve", text="Votes settled at 5 — SM signed")
        )
        texts = [
            m.content for m in rnd._mem._agent["messages"]
            if hasattr(m, "content")
        ]
        assert any(
            "finalized the ticket comment" in t_ and "SM signed" in t_
            for t_ in texts
        )

    run(t())


def test_removing_ticket_purges_its_proposed_changes(meeting):
    """A queued edit for a removed ticket must not survive — approving
    it would write to an issue the session no longer tracks."""
    async def t():
        boss = await _sm(meeting)
        await setup_round(meeting, boss)
        meeting._ingest_changes(
            {"suggested_changes": [_change(id="abc123").model_dump()]}
        )
        await meeting.handle(boss, msg("remove", key="SCRUM-1"))
        assert meeting.state.proposed_changes == []

    run(t())


def test_change_survives_ingest_via_agent_result_shape(meeting):
    """The tool emits dicts; ingest must accept raw dicts AND models."""
    async def t():
        boss = await _sm(meeting)
        await setup_round(meeting, boss)
        meeting._ingest_changes(
            {"suggested_changes": [_change(id="d1").model_dump()]}
        )
        meeting._ingest_changes(
            {"suggested_changes": [_change(id="d2", field="summary")]}
        )
        assert len(meeting.state.proposed_changes) == 2

    run(t())
