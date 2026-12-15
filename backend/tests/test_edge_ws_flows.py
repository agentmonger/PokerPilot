"""Edge suite — ws flows the happy path never exercises: leaver
completing a vote, delegate offers dying with disconnects, chat
debounce batching, private-ask routing, submit_changes' mixed results,
and RoomManager's idle eviction."""
import asyncio
import threading
import time

import app.ws as ws_mod
from app.models import SessionPhase, TicketChange, TicketType
from app.ws import RoomManager
from conftest import (
    FakeStore, FakeWS, admit_all, drain, join_as, msg, run,
    setup_round, stage,
)


async def _three(meeting):
    boss = await join_as(meeting, "boss", uid="u1", sm=True)
    dev = await join_as(meeting, "dev", uid="u2")
    sam = await join_as(meeting, "sam", uid="u3")
    await admit_all(meeting, boss)
    return boss, dev, sam


def _change(**kw):
    base = dict(
        id="chg00001",
        ticket_key="SCRUM-1",
        field="description",
        value="original value",
        reason="r",
    )
    base.update(kw)
    return TicketChange(**base)


def _gated_step(gate: threading.Event, result: dict):
    """agent_step stub that blocks a turn until `gate` opens — used to
    race an action in mid-turn. wait() returns a bool, so the naive
    `gate.wait(5) or result` yields True after set() and the turn
    crashes on a bool instead of exercising the guard."""

    def step(s):
        gate.wait(5)
        return dict(result)

    return step


# ---------- leave / disconnect interactions ----------

def test_leaver_was_last_pending_voter_reveals(meeting):
    """The last pending voter disconnecting must complete the vote —
    otherwise the room waits forever on someone who is gone."""
    async def t():
        boss, dev, sam = await _three(meeting)
        rnd = await setup_round(meeting, boss)
        await meeting.handle(dev, msg("vote", value=5))
        await meeting.disconnect(sam)
        assert rnd.state.phase == SessionPhase.REVEALED
        assert rnd.state.votes == {"dev": 5}

    run(t())


def test_disconnect_clears_delegate_offer(meeting):
    async def t():
        boss, dev, sam = await _three(meeting)
        await meeting.handle(boss, msg("delegate", name="dev"))
        assert meeting.state.delegate_offer == "dev"
        await meeting.disconnect(dev)
        assert meeting.state.delegate_offer is None

    run(t())


def test_kick_clears_delegate_offer(meeting):
    async def t():
        boss, dev, sam = await _three(meeting)
        await meeting.handle(boss, msg("delegate", name="dev"))
        await meeting.handle(boss, msg("kick", name="dev"))
        assert meeting.state.delegate_offer is None

    run(t())


# ---------- chat: debounce, private asks, log collection ----------

def test_chat_debounce_batches_into_one_agent_turn(meeting, monkeypatch):
    async def t():
        monkeypatch.setenv("CHAT_DEBOUNCE_SEC", "0.01")
        turns = []

        def _step(state):
            turns.append(state["messages"][-1].content)
            return {"discussion": "ok", "messages": state["messages"]}

        monkeypatch.setattr(ws_mod, "agent_step", _step)
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        dev = await join_as(meeting, "dev", uid="u2")
        await admit_all(meeting, boss)
        await setup_round(meeting, boss)
        # greeting turns are background tasks now — let them land, then
        # count only the flush turn
        await drain(meeting)
        turns.clear()
        await meeting.handle(dev, msg("chat", text="first"))
        await meeting.handle(dev, msg("chat", text="second"))
        await asyncio.sleep(0.1)
        await drain(meeting)
        # two messages, ONE flush — both lines ride the same event
        assert len(turns) == 1
        assert "first" in turns[0] and "second" in turns[0]

    run(t())


def test_chat_lands_in_round_log_for_extraction(meeting, monkeypatch):
    async def t():
        monkeypatch.setenv("CHAT_DEBOUNCE_SEC", "0.01")
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        dev = await join_as(meeting, "dev", uid="u2")
        await admit_all(meeting, boss)
        rnd = await setup_round(meeting, boss)
        await meeting.handle(dev, msg("chat", text="rename the title"))
        await asyncio.sleep(0.1)
        assert rnd._chat_log == ["dev: rename the title"]

    run(t())


def test_pm_prefix_routes_to_private_memory(meeting, monkeypatch):
    """'/pm ...' must answer ONLY the asker — the reply never lands in
    the shared agent log."""
    async def t():
        monkeypatch.setattr(
            ws_mod,
            "agent_step",
            lambda s: {"discussion": "just for you", "messages": []},
        )
        boss, dev, sam = await _three(meeting)
        dev.clear(); sam.clear(); boss.clear()
        await meeting.handle(dev, msg("chat", text="/pm am I a voter?"))
        whispers = dev.msgs("whisper")
        assert whispers and "just for you" in whispers[0]["message"]
        assert sam.msgs("whisper") == []
        # nothing private leaks into the room log
        assert all(
            "just for you" not in m.get("message", "")
            for m in sam.sent + boss.sent
        )

    run(t())


def test_pm_flag_same_path_as_prefix(meeting, monkeypatch):
    async def t():
        monkeypatch.setattr(
            ws_mod,
            "agent_step",
            lambda s: {"discussion": "answer", "messages": []},
        )
        boss, dev, sam = await _three(meeting)
        dev.clear()
        await meeting.handle(
            dev, msg("chat", text="private q", pm=True)
        )
        assert dev.msgs("whisper")

    run(t())


def test_pm_before_join_errors(meeting):
    async def t():
        anon = FakeWS()
        await meeting.connect(anon)
        await meeting.handle(anon, msg("chat", text="hi", pm=True))
        assert anon.errors()

    run(t())


def test_chat_log_caps_at_300(meeting, monkeypatch):
    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        rnd = await setup_round(meeting, boss)
        rnd._chat_log.extend(f"dev: line {i}" for i in range(310))
        monkeypatch.setenv("CHAT_DEBOUNCE_SEC", "0.01")
        await meeting.handle(boss, msg("chat", text="one more"))
        await asyncio.sleep(0.1)
        assert len(rnd._chat_log) == 300
        assert rnd._chat_log[-1].endswith("one more")

    run(t())


# ---------- submit_changes edges ----------

async def _round_with_changes(meeting, changes):
    boss = await join_as(meeting, "boss", uid="u1", sm=True)
    await setup_round(meeting, boss)
    meeting._queue_changes([c.model_dump() for c in changes])
    return boss


def test_submit_changes_skips_unknown_ids(meeting):
    async def t():
        boss = await _round_with_changes(meeting, [_change(id="real1")])
        boss.clear()
        await meeting.handle(
            boss,
            msg(
                "submit_changes",
                values={"real1": "edited", "ghost": "x"},
                dropped=["also-ghost"],
            ),
        )
        await drain(meeting)  # polish + writes run in a task now
        # only the real change wrote; ghosts are ignored, not fatal
        assert meeting._store.field_updates == [
            ("SCRUM-1", "description", "edited")
        ]
        assert meeting.state.proposed_changes == []

    run(t())


def test_submit_changes_empty_value_keeps_original(meeting):
    async def t():
        boss = await _round_with_changes(meeting, [_change(id="c1")])
        await meeting.handle(
            boss, msg("submit_changes", values={"c1": "   "})
        )
        await drain(meeting)
        # whitespace = "use the agent's value", not "clear the field"
        assert meeting._store.field_updates == [
            ("SCRUM-1", "description", "original value")
        ]

    run(t())


def test_submit_changes_polish_failure_writes_raw(meeting, monkeypatch):
    async def t():
        monkeypatch.setattr(
            ws_mod,
            "polish_field_updates",
            lambda *a, **k: (_ for _ in ()).throw(RuntimeError("llm down")),
        )
        boss = await _round_with_changes(meeting, [_change(id="c1")])
        await meeting.handle(
            boss, msg("submit_changes", values={"c1": "raw text"})
        )
        await drain(meeting)
        # the cleanup pass never blocks the SM's write
        assert meeting._store.field_updates == [
            ("SCRUM-1", "description", "raw text")
        ]

    run(t())


def test_submit_changes_reports_partial_failure(meeting, monkeypatch):
    async def t():
        monkeypatch.setattr(
            ws_mod, "polish_field_updates", lambda k, v: v
        )
        boss = await _round_with_changes(
            meeting, [_change(id="c1", field="summary")]
        )
        meeting._store.update_field = lambda k, f, v: False
        boss.clear()
        await meeting.handle(
            boss, msg("submit_changes", values={"c1": "x"})
        )
        await drain(meeting)
        applied = boss.msgs("changes_applied")
        assert applied and "Could not write" in applied[0]["message"]

    run(t())


def test_submit_changes_all_dropped(meeting):
    async def t():
        boss = await _round_with_changes(
            meeting, [_change(id="c1"), _change(id="c2", field="summary")]
        )
        boss.clear()
        await meeting.handle(
            boss, msg("submit_changes", dropped=["c1", "c2"])
        )
        await drain(meeting)
        assert meeting._store.field_updates == []
        assert meeting.state.proposed_changes == []
        applied = boss.msgs("changes_applied")
        assert "Rejected 2" in applied[0]["message"]

    run(t())


def test_submit_changes_untouched_proposals_stay_queued(meeting):
    """Submitting SOME ids leaves the rest in the review queue."""
    async def t():
        boss = await _round_with_changes(
            meeting,
            [
                _change(id="c1"),
                _change(id="c2", ticket_key="SCRUM-2", field="summary"),
            ],
        )
        await meeting.handle(
            boss, msg("submit_changes", values={"c1": "done"})
        )
        await drain(meeting)
        assert [c.id for c in meeting.state.proposed_changes] == ["c2"]

    run(t())


def test_submit_changes_marks_settled(meeting):
    async def t():
        boss = await _round_with_changes(meeting, [_change(id="c1")])
        await meeting.handle(
            boss, msg("submit_changes", values={"c1": "x"})
        )
        await drain(meeting)
        assert ("SCRUM-1", "description") in meeting._settled_changes

    run(t())


# ---------- approve / adjust / pick edges ----------

def test_approve_in_wrong_phase_is_noop(meeting):
    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        rnd = await setup_round(meeting, boss)  # VOTING, not PROPOSED
        boss.clear()
        await meeting.handle(boss, msg("approve"))
        assert boss.sent == []  # silent no-op, not an error
        assert not rnd.state.committed

    run(t())


def test_adjust_non_fibonacci_rejected(meeting):
    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        rnd = await setup_round(meeting, boss)
        rnd.state.phase = SessionPhase.PROPOSED
        rnd.state.proposed_points = 5
        boss.clear()
        await meeting.handle(boss, msg("adjust", value=7))
        assert boss.errors()
        assert rnd.state.phase == SessionPhase.PROPOSED

    run(t())


def test_approve_commits_and_broadcasts(meeting, monkeypatch):
    async def t():
        monkeypatch.setattr(
            ws_mod,
            "agent_step",
            lambda s: {
                "discussion": "committed",
                "committed_points": 5,
                "messages": [],
            },
        )
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        rnd = await setup_round(meeting, boss)
        rnd.state.phase = SessionPhase.PROPOSED
        rnd.state.proposed_points = 5
        boss.clear()
        await meeting.handle(boss, msg("approve"))
        # the commit is a background task now — drain before asserting
        await drain(meeting)
        assert rnd.state.committed
        assert rnd.state.phase == SessionPhase.COMMITTED
        committed = [m for m in boss.sent if m.get("event") == "committed"]
        assert committed and "5 SP" in committed[0]["message"]

    run(t())


def test_pick_same_round_is_noop(meeting):
    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        await stage(meeting, boss, "SCRUM-1")
        await meeting.handle(boss, msg("pick", key="SCRUM-1"))
        boss.clear()
        await meeting.handle(boss, msg("pick", key="SCRUM-1"))
        assert boss.sent == []  # already active — no re-present, no state

    run(t())


def test_pick_unknown_ticket_errors(meeting):
    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        await meeting.handle(boss, msg("pick", key="NOPE-99"))
        assert boss.errors()
        assert meeting.state.active_ticket is None

    run(t())


def test_close_with_no_round_is_noop(meeting):
    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        boss.clear()
        await meeting.handle(boss, msg("close"))
        assert boss.sent == []

    run(t())


# ---------- create_ticket (SM direct Jira write) ----------

def test_create_ticket_sm_only(meeting):
    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        dev = await join_as(meeting, "dev", uid="u2")
        await admit_all(meeting, boss)
        await meeting.handle(
            dev,
            msg("create_ticket", values={"summary": "Sneaky ticket"}),
        )
        assert dev.errors()
        assert not [
            t
            for t in meeting._store.list_tickets()
            if t.key.startswith("TEST-")
        ]

    run(t())


def test_create_ticket_files_and_buckets(meeting):
    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        await meeting.handle(
            boss,
            msg(
                "create_ticket",
                values={
                    "summary": "Spike: rate limiting",
                    "description": "research token buckets",
                    "issue_type": "Story",
                },
            ),
        )
        await drain(meeting)  # the Jira create runs in a task now
        (t,) = [
            x
            for x in meeting._store.list_tickets()
            if x.key.startswith("TEST-")
        ]
        assert t.summary == "Spike: rate limiting"
        assert t.description == "research token buckets"
        assert t.type == TicketType.STORY
        # lands in the shared bucket — estimable this session
        assert any(x.key == t.key for x in meeting.state.tickets)

    run(t())


def test_create_ticket_requires_summary(meeting):
    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        await meeting.handle(
            boss, msg("create_ticket", values={"summary": "   "})
        )
        assert boss.errors()
        assert not any(
            x.key.startswith("TEST-") for x in meeting.state.tickets
        )

    run(t())


def test_create_ticket_normalizes_type(meeting):
    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        await meeting.handle(
            boss,
            msg(
                "create_ticket",
                values={"summary": "X", "issue_type": "epic"},
            ),
        )
        await drain(meeting)
        (t,) = [
            x
            for x in meeting._store.list_tickets()
            if x.key.startswith("TEST-")
        ]
        assert t.type == TicketType.TASK

    run(t())


def test_create_ticket_store_failure_reports(meeting):
    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        meeting._store.create_issue = lambda *a, **k: None
        await meeting.handle(
            boss, msg("create_ticket", values={"summary": "X"})
        )
        await drain(meeting)  # the failure line arrives via the task
        assert boss.errors()
        assert not any(
            x.key.startswith("TEST-") for x in meeting.state.tickets
        )

    run(t())


def test_create_ticket_summary_too_long(meeting):
    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        await meeting.handle(
            boss,
            msg("create_ticket", values={"summary": "x" * 600}),
        )
        assert boss.errors()

    run(t())


# ---------- RoomManager ----------

def test_room_manager_create_get_and_ids():
    mgr = RoomManager(FakeStore())
    room = mgr.create()
    assert mgr.get(room.state.session_id) is room
    assert mgr.get("missing") is None
    # url-safe id — invites travel as ?session= links
    sid = room.state.session_id
    assert len(sid) >= 10 and all(
        c.isalnum() or c in "-_" for c in sid
    )


def test_room_manager_evicts_idle_room(monkeypatch):
    monkeypatch.setenv("ROOM_TTL_HOURS", "1")
    mgr = RoomManager(FakeStore())
    old = mgr.create()
    old._last_active = time.time() - 2 * 3600  # idle > TTL, empty room
    fresh = mgr.create()
    assert mgr.get(old.state.session_id) is None
    assert mgr.get(fresh.state.session_id) is fresh


def test_room_manager_keeps_connected_room(monkeypatch):
    """A room with live sockets is never evicted, however stale."""
    monkeypatch.setenv("ROOM_TTL_HOURS", "1")
    mgr = RoomManager(FakeStore())
    room = mgr.create()
    room._connections[FakeWS()] = "dev"
    room._last_active = time.time() - 10 * 3600
    mgr.create()
    assert mgr.get(room.state.session_id) is room


def test_room_manager_keeps_young_empty_room(monkeypatch):
    monkeypatch.setenv("ROOM_TTL_HOURS", "24")
    mgr = RoomManager(FakeStore())
    room = mgr.create()  # just created — no connections yet, but fresh
    mgr.create()
    assert mgr.get(room.state.session_id) is room


# ---------- end_session ----------

def test_end_session_non_sm_rejected(meeting):
    async def t():
        boss, dev, sam = await _three(meeting)
        dev.clear()
        await meeting.handle(dev, msg("end_session"))
        assert dev.errors()
        assert not meeting._ended
        assert dev.closed is None

    run(t())


def test_end_session_broadcasts_then_closes_all(meeting, monkeypatch):
    monkeypatch.setattr(
        "app.ws.generate_session_farewell", lambda facts: None
    )

    async def t():
        boss, dev, sam = await _three(meeting)
        # 'sam' leaves before the end — attendance must still credit her
        await meeting.disconnect(sam)
        boss.clear(); dev.clear()
        await meeting.handle(boss, msg("end_session"))
        for ws in (boss, dev):
            ended = ws.msgs("session_ended")
            assert ended, "everyone still connected sees the wrap-up"
            assert set(ended[0]["names"]) == {"boss", "dev", "sam"}
            # 3 gathered, nothing closed → honest line, not canned cheer
            assert ended[0]["message"] == (
                "The team gathered, but no tickets were estimated."
            )
            assert ended[0]["state"] is not None
            assert ws.closed == 4405
        # connections cleared — disconnect() can't fire left-spam or
        # wake the facilitator on a finished room
        assert not meeting._connections

    run(t())


def test_end_session_pending_joiner_gets_no_event_but_closes(meeting):
    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        waiter = FakeWS()  # connected, join requested, never admitted
        await meeting.connect(waiter)
        await meeting.handle(
            waiter, msg("join", name="waiter", uid="u9")
        )
        waiter.clear()
        await meeting.handle(boss, msg("end_session"))
        assert waiter.msgs("session_ended") == []
        assert waiter.closed == 4405

    run(t())


def test_connect_after_end_closes_4405(meeting, monkeypatch):
    monkeypatch.setattr(
        "app.ws.generate_session_farewell", lambda facts: None
    )

    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        await meeting.handle(boss, msg("end_session"))
        # solo room → the fallback admits nobody came
        ended = boss.msgs("session_ended")
        assert "invite the team" in ended[0]["message"]
        late = FakeWS()
        await meeting.connect(late)
        assert late.closed == 4405
        assert late not in meeting._connections
        assert late.sent == []  # ended rooms leak nothing

    run(t())


def test_farewell_fallback_celebrates_committed_sp(meeting):
    """The honest line for a session that actually shipped estimates."""
    facts = {
        "ended_by": "boss",
        "participants": 3,
        "tickets_covered": 4,
        "estimates_committed": 3,
        "story_points": 21,
        "votes_cast": 12,
    }
    assert meeting._farewell_fallback(facts) == (
        "4 ticket(s) covered, 21 SP committed — "
        "great estimating, team!"
    )
    # zero-commit session that did run rounds → the "close one out" arm
    facts["estimates_committed"] = 0
    assert "close one out" in meeting._farewell_fallback(facts)


def test_end_session_llm_farewell_wins_over_fallback(meeting, monkeypatch):
    """A working facilitator writes its own line — the broadcast
    carries its words, not the template."""
    monkeypatch.setattr(
        "app.ws.generate_session_farewell",
        lambda facts: "Solid sprint planning — 3 tickets locked!",
    )

    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        await meeting.handle(boss, msg("end_session"))
        ended = boss.msgs("session_ended")
        assert ended[0]["message"] == (
            "Solid sprint planning — 3 tickets locked!"
        )

    run(t())


def test_end_session_sm_note_feeds_the_llm_not_the_output(
    meeting, monkeypatch
):
    """The modal's closing note is model INPUT — it lands in the
    farewell facts, never in the broadcast verbatim."""
    seen = {}
    monkeypatch.setattr(
        "app.ws.generate_session_farewell",
        lambda facts: seen.update(facts) or "Inspired by the note!",
    )

    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        await meeting.handle(
            boss,
            msg("end_session", text="proud of this team"),
        )
        assert seen["sm_note"] == "proud of this team"
        assert boss.msgs("session_ended")[0]["message"] == (
            "Inspired by the note!"
        )
        # fallback path ignores the note entirely — no verbatim echo
        assert "proud" not in meeting._farewell_fallback(seen)

    run(t())


def _committed_round(meeting, key="SCRUM-1", points=5):
    """A round that committed — no agent needed, the fields that
    matter for wrap-up are mechanical."""
    rnd = meeting._rounds[key]
    rnd.state.committed = True
    rnd.state.proposed_points = points
    rnd.state.votes = {"dev": 3, "sam": 8}
    rnd.state.discussion_notes = ["auth flow is riskier than it looks"]
    return rnd


def test_end_session_post_jira_comments_each_committed_ticket(meeting):
    """post_jira=True → every committed ticket gets its wrap-up slice:
    SP, the vote spread, and the notes that shaped it."""
    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        rnd = await setup_round(meeting, boss)
        _committed_round(meeting)
        await meeting.handle(boss, msg("end_session", post_jira=True))
        await drain(meeting)
        comments = meeting._store.get_ticket("SCRUM-1").comments
        wrap = next(c for c in comments if "Planning-poker session" in c)
        assert "5 SP" in wrap
        assert meeting.state.session_id in wrap
        assert "dev=3, sam=8" in wrap
        assert "auth flow is riskier" in wrap
        assert rnd.state.committed

    run(t())


def test_end_session_post_jira_skips_uncommitted_rounds(meeting):
    """A closed-but-uncommitted round has no estimate to audit —
    nothing posts for it."""
    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        await setup_round(meeting, boss)
        meeting._rounds["SCRUM-1"].state.closed = True
        await meeting.handle(boss, msg("end_session", post_jira=True))
        await drain(meeting)
        assert meeting._store.get_ticket("SCRUM-1").comments == []

    run(t())


def test_end_session_without_post_jira_posts_nothing(meeting):
    """Unchecked box → no Jira writes at all."""
    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        await setup_round(meeting, boss)
        _committed_round(meeting)
        await meeting.handle(boss, msg("end_session"))
        await drain(meeting)
        assert meeting._store.get_ticket("SCRUM-1").comments == []

    run(t())


def test_wrapup_comment_failure_does_not_cancel_the_rest(meeting):
    """One failing ticket write can't eat the others' audit trail."""
    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        await setup_round(meeting, boss)
        _committed_round(meeting)
        # a second committed round on another ticket
        r2 = await setup_round(meeting, boss, key="SCRUM-2")
        _committed_round(meeting, key="SCRUM-2", points=8)
        real = meeting._store.add_comment
        def flaky(key, body):
            if key == "SCRUM-1":
                raise RuntimeError("jira down")
            return real(key, body)
        meeting._store.add_comment = flaky
        await meeting.handle(boss, msg("end_session", post_jira=True))
        await drain(meeting)
        assert meeting._store.get_ticket("SCRUM-2").comments

    run(t())

# ---------- background facilitator turns (latency refactor) ----------

def test_chat_line_broadcasts_before_the_reply(meeting):
    """The human's line must not wait on the model — it lands as its
    own push, the reply follows as a separate one."""
    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        dev = await join_as(meeting, "dev", uid="u2")
        await admit_all(meeting, boss)
        rnd = await setup_round(meeting, boss)
        await drain(meeting)
        rnd.state.agent_log.clear()
        await meeting.handle(dev, msg("chat", text="first"))
        await asyncio.sleep(0.05)          # debounce elapsed
        await drain(meeting)               # reply turn done
        log = rnd.state.agent_log
        asked = next(i for i, l in enumerate(log) if "dev asked" in l)
        reply = next(i for i, l in enumerate(log) if l == "ok")
        assert asked < reply

    run(t())


def test_join_greeting_lands_after_roster_broadcast(meeting):
    """Mid-round join: everyone sees the roster change instantly; the
    facilitator's welcome is a background line."""
    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        await admit_all(meeting, boss)
        await setup_round(meeting, boss)
        await drain(meeting)
        boss.clear()
        newdev = await join_as(meeting, "newdev", uid="u9")
        await admit_all(meeting, boss)
        await drain(meeting)
        state_i = next(
            i for i, m in enumerate(boss.sent)
            if m.get("event") == "state"
            and any(
                p["name"] == "newdev"
                for p in (m.get("state") or {}).get("participants", [])
            )
        )
        # the stub's greeting text is "ok" — the greeting is simply
        # the last agent line pushed once the task drains
        agent_i = [
            i for i, m in enumerate(boss.sent) if m.get("event") == "agent"
        ]
        assert agent_i and state_i < agent_i[-1]

    run(t())


def test_revote_mid_commit_turn_cancels_the_stale_commit(meeting, monkeypatch):
    """Approve + revote racing: the revote must stand — a commit turn
    that lands after the wipe is dropped, not applied."""
    async def t():
        gate = threading.Event()
        monkeypatch.setattr(
            ws_mod,
            "agent_step",
            _gated_step(
                gate,
                {
                    "discussion": "committed",
                    "committed_points": 5,
                    "messages": [],
                },
            ),
        )
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        rnd = await setup_round(meeting, boss)
        rnd.state.phase = SessionPhase.PROPOSED
        rnd.state.proposed_points = 5
        await meeting.handle(boss, msg("approve"))   # turn blocks on gate
        await meeting.handle(boss, msg("revote"))    # slips in mid-turn
        assert rnd.state.phase == SessionPhase.VOTING
        gate.set()
        await drain(meeting)
        assert not rnd.state.committed
        assert rnd.state.phase == SessionPhase.VOTING
        assert rnd.state.proposed_points is None

    run(t())


def test_revote_mid_propose_turn_drops_the_stale_proposal(meeting, monkeypatch):
    """Same race on propose — a proposal computed against the wiped
    deck must not resurrect."""
    async def t():
        gate = threading.Event()
        monkeypatch.setattr(
            ws_mod,
            "agent_step",
            _gated_step(
                gate,
                {
                    "discussion": "5",
                    "proposed_points": 5,
                    "messages": [],
                },
            ),
        )
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        rnd = await setup_round(meeting, boss)
        rnd.state.phase = SessionPhase.REVEALED
        rnd.state.votes = {"dev": 3, "sam": 8}
        await meeting.handle(boss, msg("propose"))   # turn blocks
        await meeting.handle(boss, msg("revote"))    # wipe mid-turn
        gate.set()
        await drain(meeting)
        assert rnd.state.phase == SessionPhase.VOTING
        assert rnd.state.proposed_points is None

    run(t())

# ---------- round timer (PP-44) ----------

def test_timer_arms_and_broadcasts_the_deadline(meeting):
    """SM arms a timebox — the deadline lands on the round and rides
    the normal state push to every client."""
    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        rnd = await setup_round(meeting, boss)
        boss.clear()
        await meeting.handle(boss, msg("timer", value=120))
        ends = rnd.state.timer_ends_at
        assert ends is not None and ends > time.time()
        st = boss.msgs("state")[-1]
        assert st["state"]["rounds"]["SCRUM-1"]["timer_ends_at"] == ends

    run(t())


def test_timer_clear_drops_the_deadline(meeting):
    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        rnd = await setup_round(meeting, boss)
        await meeting.handle(boss, msg("timer", value=60))
        await meeting.handle(boss, msg("timer", value=0))
        assert rnd.state.timer_ends_at is None

    run(t())


def test_timer_is_sm_only(meeting):
    async def t():
        boss, dev, sam = await _three(meeting)
        rnd = await setup_round(meeting, boss)
        dev.clear()
        await meeting.handle(dev, msg("timer", value=60))
        assert dev.errors()
        assert rnd.state.timer_ends_at is None

    run(t())


def test_timer_expiry_fires_one_nudge(meeting):
    """A live sleeper hits its deadline: the field clears, the chip
    drops, and the facilitator gets exactly one nudge turn."""
    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        rnd = await setup_round(meeting, boss)
        await drain(meeting)
        rnd.state.agent_log.clear()
        deadline = time.time() + 0.05
        rnd.state.timer_ends_at = deadline
        meeting._armed_timers[rnd.ticket.key] = deadline
        meeting._spawn(meeting._timer_later(rnd, deadline))
        await drain(meeting)
        assert rnd.state.timer_ends_at is None
        assert "ok" in rnd.state.agent_log
        assert rnd.ticket.key not in meeting._armed_timers

    run(t())


def test_timer_rearm_cancels_the_stale_sleeper(meeting):
    """Re-arming moves the deadline — the old sleeper wakes, sees the
    mismatch, and exits without firing or clearing the new arm."""
    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        rnd = await setup_round(meeting, boss)
        await drain(meeting)
        rnd.state.agent_log.clear()
        stale = time.time() + 0.05
        fresh = time.time() + 300
        rnd.state.timer_ends_at = fresh
        meeting._armed_timers[rnd.ticket.key] = fresh
        meeting._spawn(meeting._timer_later(rnd, stale))
        await drain(meeting)
        assert rnd.state.timer_ends_at == fresh
        assert "ok" not in rnd.state.agent_log

    run(t())


def test_timer_does_not_nudge_a_closed_round(meeting):
    """The round closed while the sleeper slept — the deadline still
    clears but no nudge lands on a dead round."""
    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        rnd = await setup_round(meeting, boss)
        rnd.state.closed = True
        meeting.state.active_ticket = None
        await drain(meeting)
        rnd.state.agent_log.clear()
        deadline = time.time() + 0.05
        rnd.state.timer_ends_at = deadline
        meeting._armed_timers[rnd.ticket.key] = deadline
        meeting._spawn(meeting._timer_later(rnd, deadline))
        await drain(meeting)
        assert rnd.state.timer_ends_at is None
        assert "ok" not in rnd.state.agent_log

    run(t())


def test_timer_mid_turn_rearm_swallows_the_stale_nudge(meeting, monkeypatch):
    """Re-arm while the nudge turn is in flight — the finished turn
    must not speak a stale "time's up" over the new countdown."""
    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        rnd = await setup_round(meeting, boss)
        await drain(meeting)  # pick/estimate narrations settle first —
        # their "ok"s landing after the clear would look like the nudge
        gate = threading.Event()
        monkeypatch.setattr(
            ws_mod,
            "agent_step",
            _gated_step(gate, {"discussion": "ok", "messages": []}),
        )
        rnd.state.agent_log.clear()
        deadline = time.time() + 0.05
        rnd.state.timer_ends_at = deadline
        meeting._armed_timers[rnd.ticket.key] = deadline
        meeting._spawn(meeting._timer_later(rnd, deadline))
        await asyncio.sleep(0.1)  # sleeper reaches the gated turn
        await meeting.handle(boss, msg("timer", value=3600))
        assert rnd.state.timer_ends_at is not None
        gate.set()
        await asyncio.sleep(0.15)  # let the stale turn finish
        assert not rnd.state.agent_log
        # leave no 1-hour sleeper pending past the test
        rnd.state.timer_ends_at = None
        for task in list(meeting._bg_tasks):
            task.cancel()

    run(t())


def test_timer_clamps_absurd_durations(meeting):
    """A client bug sending a day-long value can't spawn a day-long
    sleeper — the arm clamps to the hour a meeting fits in."""
    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        rnd = await setup_round(meeting, boss)
        await meeting.handle(boss, msg("timer", value=99999))
        ends = rnd.state.timer_ends_at
        assert ends is not None
        assert ends - time.time() <= 3600
        for task in list(meeting._bg_tasks):
            task.cancel()

    run(t())


def test_timer_noop_on_a_committed_round(meeting):
    """Committed is terminal — a countdown on a done round is noise."""
    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        rnd = await setup_round(meeting, boss)
        rnd.state.committed = True
        await meeting.handle(boss, msg("timer", value=60))
        assert rnd.state.timer_ends_at is None

    run(t())


# ---------- analyzing cue (reveal -> proposal thinking indicator) ----------

def test_reveal_shows_analyzing_cue_until_the_turn_lands(
    meeting, monkeypatch
):
    """Between reveal and proposal the room was silent for the whole
    model turn — the flag lets the UI say 'weighing the votes' instead."""
    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        dev = await join_as(meeting, "dev", uid="u2")
        await admit_all(meeting, boss)
        rnd = await setup_round(meeting, boss)
        await drain(meeting)
        gate = threading.Event()
        monkeypatch.setattr(
            ws_mod,
            "agent_step",
            _gated_step(
                gate,
                {
                    "discussion": "ok",
                    "proposed_points": 5,
                    "messages": [],
                },
            ),
        )
        await meeting.handle(dev, msg("vote", value=5))
        assert rnd.state.phase == SessionPhase.REVEALED
        assert rnd.state.analyzing is True  # cue up while the turn runs
        gate.set()
        await drain(meeting)
        assert rnd.state.analyzing is False
        assert rnd.state.phase == SessionPhase.PROPOSED

    run(t())


def test_revote_mid_analysis_still_clears_the_cue(meeting, monkeypatch):
    """The guard swallows the stale turn — and the flag must still drop,
    or the room watches a spinner forever."""
    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        dev = await join_as(meeting, "dev", uid="u2")
        await admit_all(meeting, boss)
        rnd = await setup_round(meeting, boss)
        await drain(meeting)
        gate = threading.Event()
        monkeypatch.setattr(
            ws_mod,
            "agent_step",
            _gated_step(
                gate,
                {
                    "discussion": "ok",
                    "proposed_points": 5,
                    "messages": [],
                },
            ),
        )
        await meeting.handle(dev, msg("vote", value=5))
        assert rnd.state.analyzing is True
        await meeting.handle(boss, msg("revote"))
        gate.set()
        await drain(meeting)
        assert rnd.state.analyzing is False
        assert rnd.state.phase == SessionPhase.VOTING
        assert not rnd.state.votes

    run(t())


def test_kick_completing_the_deck_also_marks_analyzing(meeting):
    """The leaver-completes-deck path folds reveal+analysis into the
    narration turn — the cue rides that reveal too."""
    async def t():
        boss, dev, sam = await _three(meeting)
        rnd = await setup_round(meeting, boss)
        await meeting.handle(dev, msg("vote", value=5))
        await meeting.handle(boss, msg("kick", name="sam"))
        assert rnd.state.phase == SessionPhase.REVEALED
        assert rnd.state.analyzing is True
        await drain(meeting)
        assert rnd.state.analyzing is False

    run(t())


def test_close_mid_analysis_drops_the_turn(meeting, monkeypatch):
    """Close leaves phase untouched — a REVEALED+closed round would let
    the stale analysis apply a proposal onto a dead round without a
    `closed` guard."""
    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        dev = await join_as(meeting, "dev", uid="u2")
        await admit_all(meeting, boss)
        rnd = await setup_round(meeting, boss)
        await drain(meeting)
        gate = threading.Event()
        monkeypatch.setattr(
            ws_mod,
            "agent_step",
            _gated_step(
                gate,
                {
                    "discussion": "ok",
                    "proposed_points": 5,
                    "messages": [],
                },
            ),
        )
        await meeting.handle(dev, msg("vote", value=5))
        assert rnd.state.analyzing is True
        await meeting.handle(boss, msg("close"))
        assert rnd.state.analyzing is False  # eager clear, not 15s later
        rnd.state.agent_log.clear()
        gate.set()
        await drain(meeting)
        # the stale proposal must not land on the closed round — the
        # only line allowed through is the close's own wrap-up
        assert rnd.state.phase == SessionPhase.REVEALED
        assert rnd.state.proposed_points is None
        assert rnd.state.agent_log == ["ok"]

    run(t())


def test_close_mid_commit_turn_drops_the_jira_write(
    meeting, monkeypatch
):
    """Approve then immediately close — the in-flight commit must not
    write story points to Jira for a round the SM aborted. Reopen +
    re-approve recovers; a wrong write doesn't."""
    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        rnd = await setup_round(meeting, boss)
        await drain(meeting)
        gate = threading.Event()
        monkeypatch.setattr(
            ws_mod,
            "agent_step",
            _gated_step(
                gate,
                {
                    "discussion": "committed",
                    "committed_points": 5,
                    "messages": [],
                },
            ),
        )
        rnd.state.phase = SessionPhase.PROPOSED
        rnd.state.proposed_points = 5
        await meeting.handle(boss, msg("approve"))  # turn blocks on gate
        await meeting.handle(boss, msg("close"))
        gate.set()
        await drain(meeting)
        assert rnd.state.committed is False
        assert "SCRUM-1" not in meeting._store.commits

    run(t())


def test_close_mid_propose_turn_drops_the_proposal(meeting, monkeypatch):
    """Same hole in _propose_later — close while the proposal turn is
    gated and the proposal must never materialize."""
    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        rnd = await setup_round(meeting, boss)
        await drain(meeting)
        gate = threading.Event()
        monkeypatch.setattr(
            ws_mod,
            "agent_step",
            _gated_step(
                gate,
                {
                    "discussion": "5",
                    "proposed_points": 5,
                    "messages": [],
                },
            ),
        )
        rnd.state.phase = SessionPhase.REVEALED
        rnd.state.votes = {"dev": 3}
        await meeting.handle(boss, msg("propose"))  # turn blocks
        await meeting.handle(boss, msg("close"))
        gate.set()
        await drain(meeting)
        assert rnd.state.proposed_points is None
        assert rnd.state.phase == SessionPhase.REVEALED

    run(t())


def test_room_stays_live_during_extraction_and_writes(
    meeting, monkeypatch
):
    """The extraction pass and the Jira writes used to hold the meeting
    lock — propose/submit froze every other action behind model latency.
    They run in tasks now: the room answers while they churn."""
    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        dev = await join_as(meeting, "dev", uid="u2")
        await admit_all(meeting, boss)
        rnd = await setup_round(meeting, boss)
        await drain(meeting)
        await meeting.handle(dev, msg("vote", value=3))
        await drain(meeting)  # reveal + stubbed analysis land

        def extract(log, ticket):
            gate.wait(5)
            return []

        gate = threading.Event()
        monkeypatch.setattr(
            ws_mod, "extract_ticket_changes", extract
        )
        rnd._chat_log = ["dev: tweak the title"]
        await meeting.handle(boss, msg("propose"))
        await asyncio.sleep(0.1)  # task sits inside the gated pass
        # under the old design this queued ~5s on _lock
        await asyncio.wait_for(
            meeting.handle(dev, msg("chat", text="still here?")), 2
        )
        gate.set()
        await drain(meeting)

        def polish(key, values):
            gate.wait(5)
            return values

        gate = threading.Event()
        monkeypatch.setattr(
            ws_mod, "polish_field_updates", polish
        )
        meeting._queue_changes([_change(id="c9").model_dump()])
        await meeting.handle(
            boss, msg("submit_changes", values={"c9": "x"})
        )
        await asyncio.sleep(0.1)  # task sits inside the gated polish
        await asyncio.wait_for(
            meeting.handle(dev, msg("chat", text="and now?")), 2
        )
        gate.set()
        await drain(meeting)
        assert meeting._store.field_updates == [
            ("SCRUM-1", "description", "x")
        ]

    run(t())


def test_stale_search_results_never_clobber_newer(meeting, monkeypatch):
    """Searches run off-lock now — a slow first query must not land its
    results over a newer search's staging (last typed wins)."""
    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        gate = threading.Event()
        real_list = meeting._store.list_tickets

        def list_tickets(jql):
            if "SCRUM" in (jql or ""):
                gate.wait(5)
            return real_list(jql)

        meeting._store.list_tickets = list_tickets
        await meeting.handle(
            boss, msg("search", text="project = SCRUM")
        )  # fetch blocks in its task
        await asyncio.sleep(0.1)
        await meeting.handle(
            boss, msg("search", text="status = Done")
        )  # newer query, ungated — lands first
        await asyncio.sleep(0.2)
        gate.set()
        await drain(meeting)
        res = boss.msgs("search_results")
        assert len(res) == 1
        assert res[0]["message"] == "status = Done"

    run(t())


def test_end_session_mid_commit_turn_drops_the_jira_write(
    meeting, monkeypatch
):
    """Approve then immediately end the session — the in-flight commit
    must not write to Jira on a dead room, and the wrap-up must not
    count a commit that never landed."""
    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        rnd = await setup_round(meeting, boss)
        await drain(meeting)
        gate = threading.Event()
        monkeypatch.setattr(
            ws_mod,
            "agent_step",
            _gated_step(
                gate,
                {
                    "discussion": "committed",
                    "committed_points": 5,
                    "messages": [],
                },
            ),
        )
        rnd.state.phase = SessionPhase.PROPOSED
        rnd.state.proposed_points = 5
        await meeting.handle(boss, msg("approve"))  # turn blocks on gate
        await meeting.handle(boss, msg("end_session"))
        gate.set()
        await drain(meeting)
        assert rnd.state.committed is False
        assert "SCRUM-1" not in meeting._store.commits

    run(t())


def test_timer_on_a_parked_round_clears_without_nudging(meeting):
    """SM arms a timebox, then switches tickets — the parked round's
    deadline clears quietly; a nudge for a round nobody's looking at
    is noise."""
    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        rnd = await setup_round(meeting, boss, "SCRUM-1")
        await stage(meeting, boss, "SCRUM-2")
        await drain(meeting)
        rnd.state.agent_log.clear()  # drop pick/estimate acks
        await meeting.handle(
            boss, msg("timer", value=1)
        )  # arm 1s on SCRUM-1's round
        assert rnd.state.timer_ends_at is not None
        await meeting.handle(boss, msg("pick", key="SCRUM-2"))  # park it
        await asyncio.sleep(1.3)
        await drain(meeting)
        assert rnd.state.timer_ends_at is None
        assert "ok" not in rnd.state.agent_log
        assert "SCRUM-1" not in meeting._armed_timers

    run(t())
