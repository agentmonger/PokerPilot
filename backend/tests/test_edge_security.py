"""Edge suite — session data never reaches non-admitted sockets, and a
removed identity can't bypass the SM gate.

SessionState carries Jira ticket data, so broadcasts must only reach
admitted participants: connected-but-unjoined sockets, pending joiners
and denied stragglers get nothing.
"""
from app.ws import MAX_NAME_LEN, MAX_QUERY_LEN, MAX_TEXT_LEN
from conftest import (
    FakeWS, admit_all, join_as, msg, run,
)


def test_connect_pushes_no_state_until_admitted(meeting):
    """A socket that opens /ws/{id} without joining sees nothing —
    previously the full SessionState was pushed on connect."""
    async def t():
        ws = FakeWS()
        await meeting.connect(ws)
        assert ws.sent == []

    run(t())


def test_pending_joiner_gets_no_broadcasts(meeting):
    """A joiner queued for SM approval is not an audience."""
    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        dev = await join_as(meeting, "dev", uid="u2")  # queued
        dev.clear()
        await meeting.handle(boss, msg("search", text="x"))
        assert dev.sent == []

    run(t())


def test_anonymous_socket_gets_no_broadcasts(meeting):
    """Someone who only opened the socket — never sent join — is not an
    audience either."""
    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        anon = FakeWS()
        await meeting.connect(anon)
        await meeting.handle(boss, msg("search", text="x"))
        await meeting.handle(boss, msg("chat", text="room chat"))
        assert anon.sent == []

    run(t())


def test_denied_joiner_socket_closes(meeting):
    """A denied joiner is told AND detached — it must not linger
    attached to the session."""
    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        dev = await join_as(meeting, "dev", uid="u2")
        await meeting.handle(boss, msg("deny_join", name="dev"))
        assert dev.errors()  # told it was declined
        assert dev.closed == 4403
        # and nothing reaches it afterwards
        dev.clear()
        await meeting.handle(boss, msg("search", text="x"))
        assert dev.sent == []

    run(t())


def test_kicked_uid_cannot_rejoin_without_approval(meeting):
    """Regression: kick used to leave the uid in _known_uids — the
    removed person could rejoin under the same uid with no approval."""
    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        dev = await join_as(meeting, "dev", uid="u2")
        await admit_all(meeting, boss)
        await meeting.handle(boss, msg("kick", name="dev"))
        assert "u2" not in meeting._known_uids
        # same uid is now a stranger — queued, not reattached
        ws2 = await join_as(meeting, "dev", uid="u2")
        assert meeting.state.pending == ["dev"]
        assert ws2.joined_name() is None

    run(t())


def test_normal_disconnect_keeps_uid_for_refresh(meeting):
    """Contrast case: an ordinary disconnect keeps the identity —
    refresh rejoin is a feature, only kicks revoke it."""
    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        dev = await join_as(meeting, "dev", uid="u2")
        await admit_all(meeting, boss)
        await meeting.disconnect(dev)
        assert "u2" in meeting._known_uids

    run(t())


def test_name_over_limit_rejected(meeting):
    async def t():
        ws = FakeWS()
        await meeting.connect(ws)
        await meeting.handle(
            ws, msg("join", name="x" * (MAX_NAME_LEN + 1))
        )
        assert ws.errors()
        assert not meeting.state.participants

    run(t())


def test_chat_over_limit_rejected(meeting):
    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        boss.clear()
        await meeting.handle(
            boss, msg("chat", text="y" * (MAX_TEXT_LEN + 1))
        )
        assert boss.errors()
        assert meeting._chat_pending == []

    run(t())


def test_search_over_limit_rejected(meeting):
    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        boss.clear()
        await meeting.handle(
            boss, msg("search", text="q" * (MAX_QUERY_LEN + 1))
        )
        assert boss.errors()
        assert not meeting.state.tickets

    run(t())


def test_oversized_change_value_rejected_without_writes(meeting):
    """A field edit beyond MAX_TEXT_LEN fails BEFORE anything pops the
    review queue or writes to the store."""
    from app.models import TicketChange

    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        await meeting.handle(boss, msg("search", text="x"))
        await meeting.handle(boss, msg("pick", key="SCRUM-1"))
        meeting._queue_changes(
            [
                TicketChange(
                    id="c1",
                    ticket_key="SCRUM-1",
                    field="description",
                    value="ok",
                ).model_dump()
            ]
        )
        boss.clear()
        await meeting.handle(
            boss,
            msg(
                "submit_changes",
                values={"c1": "v" * (MAX_TEXT_LEN + 1)},
            ),
        )
        assert boss.errors()
        assert meeting._store.field_updates == []
        # nothing popped — the proposal is still queued for review
        assert len(meeting.state.proposed_changes) == 1

    run(t())


def test_agent_log_is_capped(meeting):
    """agent_log rides every broadcast — it must stay bounded."""
    from app.ws import _LOG_CAP

    async def t():
        boss = await join_as(meeting, "boss", uid="u1", sm=True)
        for i in range(_LOG_CAP + 50):
            await meeting._line(f"line {i}")
        assert len(meeting.state.agent_log) == _LOG_CAP
        # keeps the tail — oldest lines drop off
        assert meeting.state.agent_log[-1] == f"line {_LOG_CAP + 49}"

    run(t())
