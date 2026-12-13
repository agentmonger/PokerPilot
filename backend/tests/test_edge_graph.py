"""Edge suite — graph.py's tolerant parsing: the tool-call repairer
that rescues malformed LLM output, and the two one-shot LLM passes
(extraction + polish) with their fallback contracts.

These functions exist because small models drift off-schema — the
suites pin the exact shapes we must tolerate and the ones we must
reject.
"""
import importlib
from types import SimpleNamespace

# app.agent.__init__ re-exports the compiled graph as `graph` — grab the
# module itself via importlib so the helper functions are reachable.
graph = importlib.import_module("app.agent.graph")
from app.models import Ticket

from langchain_core.messages import AIMessage


class _LLM:
    def __init__(self, out):
        self.out = out

    def invoke(self, _msgs):
        return SimpleNamespace(content=self.out)


# ---------- _repair_tool_calls ----------

def test_repair_json_shaped_fake_call():
    resp = AIMessage(
        content='Sure! {"name": "propose", "parameters": {"points": 8}}'
    )
    fixed = graph._repair_tool_calls(resp)
    assert fixed.tool_calls[0]["name"] == "propose"
    assert fixed.tool_calls[0]["args"] == {"points": 8}
    # the fake call is stripped from the spoken text
    assert '{"name"' not in fixed.content


def test_repair_bracket_shaped_fake_call():
    resp = AIMessage(content="Let me check [get_votes()] first")
    fixed = graph._repair_tool_calls(resp)
    assert fixed.tool_calls[0]["name"] == "get_votes"


def test_repair_narrated_proposal():
    resp = AIMessage(content="I propose an estimate of 8 for this.")
    fixed = graph._repair_tool_calls(resp)
    assert fixed.tool_calls[0]["name"] == "propose"
    assert fixed.tool_calls[0]["args"]["points"] == 8


def test_repair_ignores_non_tool_brackets():
    resp = AIMessage(content="(the facilitator) welcomes everyone")
    assert graph._repair_tool_calls(resp) is resp


def test_repair_ignores_non_fibonacci_prose():
    """'propose 6' must not be forced into a tool call — the deck is
    fixed, and a bad guess is worse than no call."""
    resp = AIMessage(content="I propose 6 points")
    assert graph._repair_tool_calls(resp) is resp


def test_repair_passthrough_real_tool_calls():
    resp = AIMessage(
        content="",
        tool_calls=[
            {
                "name": "get_votes",
                "args": {},
                "id": "real1",
                "type": "tool_call",
            }
        ],
    )
    assert graph._repair_tool_calls(resp) is resp


def test_repair_unparseable_json_args_empty():
    resp = AIMessage(
        content='{"name": "add_note", "parameters": {not json}}'
    )
    fixed = graph._repair_tool_calls(resp)
    assert fixed.tool_calls[0]["name"] == "add_note"
    assert fixed.tool_calls[0]["args"] == {}  # still converted — intent kept


# ---------- _parse_extracted_changes (untested edges) ----------

def test_parse_changes_no_json_returns_none():
    assert graph._parse_extracted_changes("no changes at all", "K-1") is None


def test_parse_changes_non_dict_json_returns_none():
    assert graph._parse_extracted_changes("[1, 2, 3]", "K-1") is None


def test_parse_changes_drops_empty_values():
    out = graph._parse_extracted_changes(
        '{"summary": "", "description": {"value": "  ", "reason": "x"}}',
        "K-1",
    )
    assert out == []  # parsed, but nothing worth proposing


def test_parse_changes_unknown_fields_dropped():
    out = graph._parse_extracted_changes(
        '{"assignee": {"value": "maya"}, "priority": "high",'
        ' "labels": "backend"}',
        "K-1",
    )
    # non-editable fields are dropped, the one real field survives
    assert len(out) == 1 and out[0].field == "labels"


# ---------- polish_field_updates ----------

def test_polish_llm_down_returns_values_unchanged(monkeypatch):
    monkeypatch.setattr(graph, "_get_llm", lambda: None)
    values = {"summary": "fix teh title"}
    assert graph.polish_field_updates("K-1", values) is values


def test_polish_unparseable_falls_back_to_raw(monkeypatch):
    monkeypatch.setattr(graph, "_get_llm", lambda: _LLM("no json here"))
    values = {"summary": "fix teh title"}
    assert graph.polish_field_updates("K-1", values) is values


def test_polish_non_dict_json_falls_back(monkeypatch):
    monkeypatch.setattr(graph, "_get_llm", lambda: _LLM("[1,2]"))
    values = {"summary": "x"}
    assert graph.polish_field_updates("K-1", values) is values


def test_polish_cleans_and_keeps_missing_fields(monkeypatch):
    monkeypatch.setattr(
        graph,
        "_get_llm",
        lambda: _LLM('{"summary": "Fix the title"}'),
    )
    out = graph.polish_field_updates(
        "K-1", {"summary": "fix teh title", "description": "raw desc"}
    )
    assert out == {
        "summary": "Fix the title",
        "description": "raw desc",
    }


def test_polish_empty_model_value_keeps_sm_text(monkeypatch):
    """An empty model answer must not blank the SM's wording."""
    monkeypatch.setattr(
        graph, "_get_llm", lambda: _LLM('{"summary": ""}')
    )
    out = graph.polish_field_updates("K-1", {"summary": "keep this"})
    assert out["summary"] == "keep this"


# ---------- extract_ticket_changes ----------

def test_extract_llm_down_returns_none(monkeypatch):
    """None = 'no usable answer' — the caller leaves the cursor so
    Review can retry instead of losing the discussion."""
    monkeypatch.setattr(graph, "_get_llm", lambda: None)
    assert (
        graph.extract_ticket_changes(
            ["dev: change title"], Ticket(key="K-1", summary="s")
        )
        is None
    )


def test_extract_valid_json_returns_changes(monkeypatch):
    monkeypatch.setattr(
        graph,
        "_get_llm",
        lambda: _LLM(
            '{"title": {"value": "New title", "reason": "dev asked"}}'
        ),
    )
    out = graph.extract_ticket_changes(
        ["dev: rename it"], Ticket(key="K-1", summary="s")
    )
    assert len(out) == 1
    assert out[0].field == "summary"  # alias mapped
    assert out[0].ticket_key == "K-1"
    assert out[0].reason == "dev asked"


def test_extract_garbage_returns_none(monkeypatch):
    monkeypatch.setattr(graph, "_get_llm", lambda: _LLM("??"))
    assert (
        graph.extract_ticket_changes(
            ["chat"], Ticket(key="K-1", summary="s")
        )
        is None
    )
