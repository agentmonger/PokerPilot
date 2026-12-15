"""Proposed ticket changes: discussion chat is collected per round and
a one-shot extractor queues field edits at the review moment — the SM
approves each one, nothing reaches Jira without an Apply click."""
from app.models import SessionPhase, TicketChange
from conftest import (
    admit_all, drain, join_as, msg, participant, run, setup_round,
    stage,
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


def test_queue_moves_change_into_state(meeting):
    """Extracted changes land in state.proposed_changes."""
    async def t():
        boss = await _sm(meeting)
        await setup_round(meeting, boss)
        meeting._queue_changes([_change().model_dump()])
        assert len(meeting.state.proposed_changes) == 1
        assert meeting.state.proposed_changes[0].field == "description"

    run(t())


def test_queue_dedupes_by_id(meeting):
    async def t():
        boss = await _sm(meeting)
        await setup_round(meeting, boss)
        c = _change().model_dump()
        meeting._queue_changes([c])
        meeting._queue_changes([c])
        assert len(meeting.state.proposed_changes) == 1

    run(t())


def test_refined_request_replaces_pending_value(meeting):
    """A second suggestion for the same ticket+field updates the pending
    card — one card per field, latest merged text wins (no doubles)."""
    async def t():
        boss = await _sm(meeting)
        await setup_round(meeting, boss)
        meeting._queue_changes([_change(id="c1").model_dump()])
        meeting._queue_changes(
            [_change(id="c2", value="include name, age, address")]
        )
        assert len(meeting.state.proposed_changes) == 1
        assert (
            meeting.state.proposed_changes[0].value
            == "include name, age, address"
        )
        # a different field on the same ticket is a separate card
        meeting._queue_changes([_change(id="c3", field="summary")])
        assert len(meeting.state.proposed_changes) == 2

    run(t())


def test_settled_change_is_never_requeued(meeting):
    """Once the SM applies or rejects a field, an extraction re-run
    must not resurrect the card — the decision is final."""
    async def t():
        boss = await _sm(meeting)
        await setup_round(meeting, boss)
        meeting._queue_changes([_change(id="abc123").model_dump()])
        await meeting.handle(boss, msg("reject_change", key="abc123"))
        meeting._queue_changes([_change(id="zzz999").model_dump()])
        assert meeting.state.proposed_changes == []

    run(t())


def test_round_turn_shows_pending_edits_to_agent(meeting):
    """The agent sees what's already queued — that's what lets it talk
    about pending edits accurately instead of guessing."""
    async def t():
        boss = await _sm(meeting)
        rnd = await setup_round(meeting, boss)
        meeting._queue_changes([_change(id="abc123").model_dump()])
        await rnd._agent_turn("chat arrives")
        texts = [
            m.content
            for m in rnd._mem._agent["messages"]
            if hasattr(m, "content")
        ]
        assert any("queued edits pending SM review" in t_ for t_ in texts)
        assert any("New description text" in t_ for t_ in texts)

    run(t())


def test_approve_change_writes_to_store(meeting):
    async def t():
        boss = await _sm(meeting)
        await setup_round(meeting, boss)
        meeting._queue_changes([_change(id="abc123").model_dump()])
        await meeting.handle(boss, msg("approve_change", key="abc123"))
        await drain(meeting)  # the Jira write runs in a task now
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
        meeting._queue_changes([_change(id="abc123").model_dump()])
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
        meeting._queue_changes([_change(id="abc123").model_dump()])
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
        meeting._queue_changes([_change(id="abc123").model_dump()])
        await meeting.handle(boss, msg("approve_change", key="abc123"))
        await drain(meeting)  # the Jira write runs in a task now
        ticket = rnd.ticket
        assert ticket.description == "New description text"
        in_bucket = next(
            t for t in meeting.state.tickets if t.key == "SCRUM-1"
        )
        assert in_bucket.description == "New description text"

    run(t())


def test_extractor_parser_maps_aliases_and_shapes():
    """The extractor's JSON answer is parsed tolerantly — prose around
    the JSON, 'title'/'tag' aliases normalized, unknown fields dropped."""
    from app.agent.graph import _parse_extracted_changes

    out = _parse_extracted_changes(
        'Sure! {"title": {"value": "Create report page",'
        ' "reason": "dev asked"}, "description": {"value":'
        ' "fields for registration", "reason": "tester"},'
        ' "status": {"value": "Done", "reason": "x"}} done.',
        "SCRUM-1",
    )
    assert out is not None
    by_field = {c.field: c.value for c in out}
    assert by_field == {
        "summary": "Create report page",
        "description": "fields for registration",
    }


def test_extractor_parser_ignores_empty_and_garbage():
    from app.agent.graph import _parse_extracted_changes

    # unparseable -> None (caller keeps the cursor; review can retry)
    assert _parse_extracted_changes("no json here", "SCRUM-1") is None
    assert _parse_extracted_changes("{bad json", "SCRUM-1") is None
    assert _parse_extracted_changes('["a","b"]', "SCRUM-1") is None
    # legit "nothing to change" -> empty list
    assert _parse_extracted_changes("{}", "SCRUM-1") == []
    assert _parse_extracted_changes(
        '{"description": {"value": "  ", "reason": "x"}}', "SCRUM-1"
    ) == []


def test_extractor_parser_accepts_bare_string_values():
    """Small models simplify the schema — {"summary": "text"} must
    still land as a change, not be silently dropped."""
    from app.agent.graph import _parse_extracted_changes

    out = _parse_extracted_changes(
        '{"summary": "New title", "labels": "bug, ui"}', "SCRUM-1"
    )
    assert out is not None
    by_field = {c.field: c.value for c in out}
    assert by_field == {"summary": "New title", "labels": "bug, ui"}


def test_approve_change_writes_sm_edited_value(meeting):
    """The SM can rewrite the proposed value in the review modal —
    the edited text is what reaches Jira, not the agent's draft."""
    async def t():
        boss = await _sm(meeting)
        rnd = await setup_round(meeting, boss)
        meeting._queue_changes([_change(id="abc123").model_dump()])
        await meeting.handle(
            boss,
            msg(
                "approve_change",
                key="abc123",
                text="SM corrected the description",
            ),
        )
        await drain(meeting)  # the Jira write runs in a task now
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
        # the commit turn is a background task — drain before reading
        # the agent memory
        await drain(meeting)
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
        meeting._queue_changes([_change(id="abc123").model_dump()])
        await meeting.handle(boss, msg("remove", key="SCRUM-1"))
        assert meeting.state.proposed_changes == []

    run(t())


def test_queue_accepts_dicts_and_models(meeting):
    """Extraction produces TicketChange models; the queue also accepts
    raw dicts of the same shape."""
    async def t():
        boss = await _sm(meeting)
        await setup_round(meeting, boss)
        meeting._queue_changes([_change(id="d1").model_dump()])
        meeting._queue_changes([_change(id="d2", field="summary")])
        assert len(meeting.state.proposed_changes) == 2

    run(t())


async def _open_refining(meeting, boss):
    """Pick without estimate — the round sits in REFINING."""
    await stage(meeting, boss, "SCRUM-1")
    await meeting.handle(boss, msg("pick", key="SCRUM-1"))
    return meeting._rounds["SCRUM-1"]


def test_refining_blocks_votes_until_estimate(meeting):
    """Discussion first: votes cast before 'estimate' are rejected —
    cards open only when the SM says the talk is done."""
    async def t():
        boss = await _sm(meeting)
        dev = await join_as(meeting, "dev", uid="u2")
        await admit_all(meeting, boss)
        rnd = await _open_refining(meeting, boss)
        assert rnd.state.phase == SessionPhase.REFINING
        dev.clear()
        await meeting.handle(dev, msg("vote", value=5))
        assert dev.errors()
        assert rnd.state.votes == {}
        # voter can't start estimating either — SM only
        await meeting.handle(dev, msg("estimate"))
        assert dev.errors()
        assert rnd.state.phase == SessionPhase.REFINING
        await meeting.handle(boss, msg("estimate"))
        assert rnd.state.phase == SessionPhase.VOTING
        await meeting.handle(dev, msg("vote", value=5))
        assert rnd.state.votes == {"dev": 5}

    run(t())


def test_chat_stamps_last_chat_at_for_idle_cue(meeting):
    """Every public chat line resets the idle clock the frontend uses
    for its 'ready for review' pulse."""
    async def t():
        boss = await _sm(meeting)
        dev = await join_as(meeting, "dev", uid="u2")
        await admit_all(meeting, boss)
        rnd = await _open_refining(meeting, boss)
        assert rnd.state.last_chat_at is None
        assert rnd.state.idle_review_sec > 0
        await meeting.handle(
            dev, msg("chat", text="the scope looks off")
        )
        assert rnd.state.last_chat_at is not None

    run(t())


def test_review_runs_extraction_and_reports(meeting, monkeypatch):
    """The Review button triggers the one-shot extraction over the
    collected discussion and reports how many edits it found."""
    import app.ws as ws_mod

    monkeypatch.setattr(
        ws_mod,
        "extract_ticket_changes",
        lambda log, ticket: [_change(id="rev1")],
    )

    async def t():
        boss = await _sm(meeting)
        rnd = await _open_refining(meeting, boss)
        rnd._chat_log = ["dev: change the title"]
        boss.clear()
        await meeting.handle(boss, msg("review"))
        await drain(meeting)  # extraction + `reviewed` run in a task now
        events = [m for m in boss.sent if m.get("event") == "reviewed"]
        assert events and events[-1]["message"] == "1"
        assert len(meeting.state.proposed_changes) == 1

    run(t())


def test_submit_changes_polishes_once_writes_all(meeting, monkeypatch):
    """Single submit: dropped ids settle as rejected, kept values get
    ONE polish pass, then every field writes to the store."""
    import app.ws as ws_mod

    polish_calls = []
    monkeypatch.setattr(
        ws_mod,
        "polish_field_updates",
        lambda key, values: polish_calls.append(values)
        or {f: v.upper() for f, v in values.items()},
    )

    async def t():
        boss = await _sm(meeting)
        await setup_round(meeting, boss)
        meeting._queue_changes(
            [
                _change(id="a1", field="description"),
                _change(id="b2", field="summary"),
                _change(id="c3", field="labels"),
            ]
        )
        await meeting.handle(
            boss,
            msg(
                "submit_changes",
                values={
                    "a1": "edited desc",
                    "b2": "edited title",
                },
                dropped=["c3"],
            ),
        )
        await drain(meeting)  # polish + writes run in a task now
        # one polish call for the ticket, both kept fields together
        assert polish_calls == [
            {"description": "edited desc", "summary": "edited title"}
        ]
        assert sorted(meeting._store.field_updates) == [
            ("SCRUM-1", "description", "EDITED DESC"),
            ("SCRUM-1", "summary", "EDITED TITLE"),
        ]
        assert meeting.state.proposed_changes == []
        # dropped field is settled — extraction can't resurrect it
        assert ("SCRUM-1", "labels") in meeting._settled_changes

    run(t())


def test_extract_runs_only_when_chat_grew(meeting, monkeypatch):
    """The cursor guard: no new chat since the last pass → no LLM call;
    extraction is a per-review-moment cost, not per message."""
    import app.ws as ws_mod

    calls = []
    monkeypatch.setattr(
        ws_mod,
        "extract_ticket_changes",
        lambda log, ticket: calls.append(len(log)) or [_change()],
    )

    async def t():
        boss = await _sm(meeting)
        rnd = await setup_round(meeting, boss)
        rnd._chat_log = ["dev: change the title"]
        await meeting._extract_changes(rnd)
        assert len(calls) == 1
        # second pass with no new chat — skipped entirely
        await meeting._extract_changes(rnd)
        assert len(calls) == 1
        assert len(meeting.state.proposed_changes) == 1

    run(t())


def test_extract_failure_leaves_cursor_for_retry(meeting, monkeypatch):
    """An unusable LLM answer (None) must NOT advance the cursor —
    the next Review click re-runs over the same discussion."""
    import app.ws as ws_mod

    calls = []
    monkeypatch.setattr(
        ws_mod,
        "extract_ticket_changes",
        lambda log, ticket: calls.append(1) or None,
    )

    async def t():
        boss = await _sm(meeting)
        rnd = await setup_round(meeting, boss)
        rnd._chat_log = ["dev: change the title"]
        await meeting._extract_changes(rnd)
        assert calls == [1] and rnd._chat_extracted == 0
        # retry re-runs — the cursor was never consumed
        await meeting._extract_changes(rnd)
        assert calls == [1, 1]

    run(t())
