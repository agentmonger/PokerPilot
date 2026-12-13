"""Edge suite — _AgentMemory: history compaction, whisper scrubbing,
the silent-model retry, phase-prefix stripping and bound delivery.

These are the privacy + token-budget internals: a wrong cut splits a
tool-call chain, a missed scrub leaks a private message into history,
and a silent model used to dead-end the turn.
"""
import app.ws as ws_mod
from app.ws import _AgentMemory
from conftest import run

from langchain_core.messages import AIMessage, HumanMessage


def _mem(whisper=None):
    async def _noop(name, text):
        pass

    return _AgentMemory(None, object(), whisper or _noop)


def test_compact_history_trims_at_human_boundaries(monkeypatch):
    """Compaction may only cut where a new event-turn starts — splitting
    an AI tool_call from its ToolMessage corrupts the graph."""
    monkeypatch.setenv("AGENT_HISTORY_TURNS", "2")
    mem = _mem()
    mem._agent["messages"] = [
        HumanMessage("h1"),
        AIMessage("r1"),
        HumanMessage("h2"),
        AIMessage("r2"),
        HumanMessage("h3"),
        AIMessage("r3"),
    ]
    mem._compact_history()
    msgs = mem._agent["messages"]
    humans = [m for m in msgs if m.type == "human"]
    assert [h.content for h in humans] == ["h2", "h3"]
    assert msgs[0].type == "human"  # cut lands on a boundary


def test_compact_history_keeps_all_under_limit(monkeypatch):
    monkeypatch.setenv("AGENT_HISTORY_TURNS", "5")
    mem = _mem()
    mem._agent["messages"] = [HumanMessage("h1"), AIMessage("r1")]
    mem._compact_history()
    assert len(mem._agent["messages"]) == 2


def test_compact_history_shifts_scrub_cursor(monkeypatch):
    monkeypatch.setenv("AGENT_HISTORY_TURNS", "1")
    mem = _mem()
    mem._scrub_idx = 4
    mem._agent["messages"] = [
        HumanMessage("h1"), AIMessage("a"), AIMessage("b"),
        HumanMessage("h2"), AIMessage("c"),
    ]
    mem._compact_history()
    # cut was index 3 — cursor slides so already-clean messages
    # aren't rescanned on later turns
    assert mem._scrub_idx == 1


def test_scrub_whispers_redacts_only_whisper_args():
    mem = _mem()
    mem._agent["messages"] = [
        AIMessage(
            content="",
            tool_calls=[
                {
                    "name": "whisper",
                    "args": {"name": "dev", "message": "top secret"},
                    "id": "c1",
                    "type": "tool_call",
                },
                {
                    "name": "add_note",
                    "args": {"note": "keep me"},
                    "id": "c2",
                    "type": "tool_call",
                },
            ],
        ),
        HumanMessage("next"),
    ]
    mem._scrub_whispers()
    tcs = mem._agent["messages"][0].tool_calls
    whisper_call = next(t for t in tcs if t["name"] == "whisper")
    assert whisper_call["args"]["message"] == "<private>"
    # recipient name stays — it's the content that's private
    assert whisper_call["args"]["name"] == "dev"
    # other tool calls untouched
    note_call = next(t for t in tcs if t["name"] == "add_note")
    assert note_call["args"]["note"] == "keep me"


def test_scrub_whispers_is_incremental():
    """The cursor means each message is visited once, not every turn."""
    mem = _mem()
    mem._agent["messages"] = [
        AIMessage(
            content="",
            tool_calls=[
                {
                    "name": "whisper",
                    "args": {"name": "dev", "message": "s1"},
                    "id": "c1",
                    "type": "tool_call",
                }
            ],
        )
    ]
    mem._scrub_whispers()
    assert mem._scrub_idx == 1
    # a second pass must not rewrite history — and a mutation that would
    # reveal a rescan stays clean
    mem._agent["messages"][0].tool_calls[0]["args"]["message"] = "back!"
    mem._agent["messages"].append(HumanMessage("later"))
    mem._scrub_whispers()
    assert (
        mem._agent["messages"][0].tool_calls[0]["args"]["message"]
        == "back!"  # index 0 not rescanned
    )


def test_turn_retries_once_when_model_silent(meeting, monkeypatch):
    """A turn with no discussion and no whispers nudges the model once
    instead of dead-ending."""
    calls = []

    def _step(state):
        calls.append(state)
        if len(calls) == 1:
            return {"messages": []}
        return {"discussion": "now I speak", "messages": []}

    monkeypatch.setattr(ws_mod, "agent_step", _step)
    mem = _mem()

    async def t():
        result = await mem.turn("hi", participants=[], phase="meeting")
        assert result["discussion"] == "now I speak"
        assert len(calls) == 2
        # the retry carries the "you stayed silent" nudge
        last = calls[1]["messages"][-1]
        assert "stayed silent" in last.content

    run(t())


def test_turn_raises_when_model_silent_twice(meeting, monkeypatch):
    monkeypatch.setattr(
        ws_mod, "agent_step", lambda s: {"messages": []}
    )
    mem = _mem()

    async def t():
        import pytest

        with pytest.raises(RuntimeError, match="no response"):
            await mem.turn("hi", participants=[], phase="meeting")

    run(t())


def test_turn_strips_echoed_phase_prefix(meeting, monkeypatch):
    monkeypatch.setattr(
        ws_mod,
        "agent_step",
        lambda s: {
            "discussion": "[phase: voting] welcome back",
            "messages": [],
        },
    )
    mem = _mem()

    async def t():
        result = await mem.turn("x", participants=[], phase="voting")
        assert result["discussion"] == "welcome back"

    run(t())


def test_turn_delivers_whispers_via_bound_fn(meeting, monkeypatch):
    sent = []

    async def whisper(name, text):
        sent.append((name, text))

    monkeypatch.setattr(
        ws_mod,
        "agent_step",
        lambda s: {
            "whispers": [{"to": "dev", "text": "secret"}],
            "messages": [],
        },
    )
    mem = _mem(whisper=whisper)

    async def t():
        result = await mem.turn("x", participants=[], phase="meeting")
        # whispered turns count as "spoke" — no silent-retry
        assert sent == [("dev", "secret")]
        assert result.get("discussion") is None

    run(t())


def test_turn_injects_phase_into_event(meeting, monkeypatch):
    seen = []
    monkeypatch.setattr(
        ws_mod,
        "agent_step",
        lambda s: (
            seen.append(s["messages"][-1].content),
            {"discussion": "ok", "messages": []},
        )[1],
    )
    mem = _mem()

    async def t():
        await mem.turn("hello team", participants=[], phase="refining")
        assert seen[0].startswith("[phase: refining]")

    run(t())
