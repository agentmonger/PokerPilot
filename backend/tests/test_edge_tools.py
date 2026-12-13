"""Edge suite — the agent's 10 tools, called directly with injected
state. These are the guards the LLM can't bypass: Fibonacci checks,
reveal gating, whisper recipient validation, and the Jira writes that
commit_estimate performs."""
from langchain_core.messages import ToolMessage

from app.agent.tools import (
    add_note,
    commit_estimate,
    get_discussion,
    get_participants,
    get_ticket,
    get_votes,
    propose,
    reveal,
    start_discussion,
    whisper,
)
from app.models import LinkedTicket, Participant, Ticket
from conftest import FakeStore


def _tool_msgs(cmd) -> list[str]:
    return [m.content for m in cmd.update["messages"]]


def test_get_ticket_without_round():
    assert "No ticket selected" in get_ticket.func(state={})


def test_get_ticket_renders_extras_and_links():
    t = Ticket(
        key="DEMO-1",
        summary="Sign-in",
        description="desc",
        labels=["auth"],
        extra={"Priority": "High"},
        links=[
            LinkedTicket(
                relation="blocks", key="DEMO-7",
                summary="Rate limiting", status="To Do",
            )
        ],
    )
    out = get_ticket.func(state={"ticket": t})
    assert "DEMO-1" in out and "Sign-in" in out
    assert "Priority" in out  # extra fields surface for the model
    assert "blocks DEMO-7" in out


def test_get_participants_marks_roles_and_votes():
    state = {
        "participants": [
            Participant(name="boss", is_scrum_master=True),
            Participant(name="dev"),
            Participant(name="sam"),
        ],
        "votes": {"dev": 5},
    }
    out = get_participants.func(state=state)
    assert "boss (Scrum Master): — Scrum Masters don't vote" in out
    assert "dev (voter): voted" in out
    assert "sam (voter): pending" in out


def test_get_participants_empty_room():
    assert get_participants.func(state={"participants": []}) == (
        "The room is empty."
    )


def test_get_votes_average_and_spread():
    out = get_votes.func(state={"votes": {"dev": 3, "sam": 8, "kay": 5}})
    assert "average: 5.3" in out
    assert "spread: 5" in out


def test_get_votes_empty():
    assert get_votes.func(state={"votes": {}}) == "No votes yet."


def test_get_discussion_notes_and_empty():
    assert (
        get_discussion.func(state={"discussion_notes": ["dev: risky"]})
        == "- dev: risky"
    )
    assert get_discussion.func(state={}) == "No discussion yet."


def test_reveal_rejected_while_pending():
    cmd = reveal.func(
        state={
            "participants": [
                Participant(name="dev"),
                Participant(name="sam"),
            ],
            "votes": {"dev": 5},
        },
        tool_call_id="t1",
    )
    assert "Cannot reveal" in _tool_msgs(cmd)[0]
    assert "sam" in _tool_msgs(cmd)[0]
    assert "reveal_votes" not in cmd.update


def test_reveal_rejected_with_no_votes():
    # the pending check fires first — an all-SM roster is the only way
    # to reach the "no votes" branch (no voters, empty votes)
    cmd = reveal.func(
        state={
            "participants": [
                Participant(name="boss", is_scrum_master=True)
            ],
            "votes": {},
        },
        tool_call_id="t1",
    )
    assert "no votes" in _tool_msgs(cmd)[0]


def test_reveal_succeeds_when_all_voted():
    cmd = reveal.func(
        state={
            "participants": [
                Participant(name="boss", is_scrum_master=True),
                Participant(name="dev"),
            ],
            "votes": {"dev": 8},
        },
        tool_call_id="t1",
    )
    assert cmd.update["reveal_votes"] is True


def test_add_note_emits_delta():
    # the tool returns only the new note — the channel's append reducer
    # merges it, so parallel add_note calls can't collide
    cmd = add_note.func(
        "dev: touches infra",
        state={"discussion_notes": ["prior note"]},
        tool_call_id="t1",
    )
    assert cmd.update["discussion_notes"] == ["dev: touches infra"]


def test_whisper_rejects_unknown_name():
    cmd = whisper.func(
        "ghost", "hi", state={"participants": [Participant(name="dev")]},
        tool_call_id="t1",
    )
    assert "Rejected" in _tool_msgs(cmd)[0]
    assert cmd.update.get("whispers") is None


def test_whisper_queues_for_known_participant():
    cmd = whisper.func(
        "dev", "psst", state={"participants": [Participant(name="dev")]},
        tool_call_id="t1",
    )
    assert cmd.update["whispers"] == [{"to": "dev", "text": "psst"}]


def test_start_discussion_sets_flag():
    cmd = start_discussion.func(state={}, tool_call_id="t1")
    assert cmd.update["needs_discussion"] is True


def test_propose_rejects_non_fibonacci():
    cmd = propose.func(
        4, "rationale", state={}, tool_call_id="t1"
    )
    assert "Rejected" in _tool_msgs(cmd)[0]
    assert "proposed_points" not in cmd.update


def test_propose_sets_points_comment_and_clears_discussion():
    cmd = propose.func(
        8,
        "median of the spread",
        state={"needs_discussion": True},
        tool_call_id="t1",
        comment="spread was 3/8",
    )
    assert cmd.update["proposed_points"] == 8
    assert cmd.update["proposed_comment"] == "spread was 3/8"
    assert cmd.update["needs_discussion"] is False


def test_commit_estimate_rejects_non_fibonacci():
    store = FakeStore()
    cmd = commit_estimate.func(
        7, "why", state={"ticket": Ticket(key="SCRUM-1", summary="s"),
                         "store": store},
        tool_call_id="t1",
    )
    assert "Rejected" in _tool_msgs(cmd)[0]
    assert store.commits == {}  # nothing written


def test_commit_estimate_writes_store():
    store = FakeStore()
    ticket = Ticket(key="SCRUM-1", summary="s")
    cmd = commit_estimate.func(
        8, "agreed on 8", state={"ticket": ticket, "store": store},
        tool_call_id="t1",
    )
    assert cmd.update["committed_points"] == 8
    assert store.commits["SCRUM-1"] == 8
    # the comment the SM signed off on is posted verbatim
    assert store._tickets["SCRUM-1"].comments == ["agreed on 8"]


def test_tool_messages_carry_their_call_id():
    cmd = start_discussion.func(state={}, tool_call_id="call_42")
    msg = cmd.update["messages"][0]
    assert isinstance(msg, ToolMessage)
    assert msg.tool_call_id == "call_42"
