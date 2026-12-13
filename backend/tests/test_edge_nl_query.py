"""Edge suite — NL -> JQL translation: status canonicalization, project
scoping, fence stripping, INVALID handling, and the validate-retry.

The LLM is stubbed with canned answers — these tests cover the
deterministic enforcement wrapped around it, which is where bad JQL
used to leak through.
"""
from types import SimpleNamespace

import pytest

import app.jira.nl_query as nlq


class _SeqLLM:
    """Answers invoke() with canned contents, in order."""

    def __init__(self, *outs: str):
        self.outs = list(outs)
        self.prompts: list[str] = []

    def invoke(self, prompt):
        self.prompts.append(str(prompt))
        return SimpleNamespace(content=self.outs.pop(0))


def _llm(monkeypatch, *outs: str) -> _SeqLLM:
    llm = _SeqLLM(*outs)
    monkeypatch.setattr(nlq, "_get_llm", lambda: llm)
    return llm


# ---------- _canon_status ----------

def test_canon_status_maps_space_case_insensitive():
    statuses = ["To Do", "In Progress", "Done"]
    assert nlq._canon_status("todo", statuses) == '"To Do"'
    assert nlq._canon_status("inprogress", statuses) == '"In Progress"'
    assert nlq._canon_status('"Done"', statuses) == '"Done"'


def test_canon_status_unknown_still_quoted():
    assert nlq._canon_status("Gone Away", ["To Do"]) == '"Gone Away"'


# ---------- _normalize_statuses ----------

def test_normalize_eq_status():
    out = nlq._normalize_statuses(
        "status = To Do", ["To Do", "In Progress"]
    )
    assert out == 'status = "To Do"'


def test_normalize_in_status_list():
    out = nlq._normalize_statuses(
        "status in (To Do, In Progress)", ["To Do", "In Progress"]
    )
    assert out == 'status IN ("To Do", "In Progress")'


def test_normalize_leaves_other_clauses_alone():
    jql = 'project = SCRUM AND assignee = "Maya"'
    assert nlq._normalize_statuses(jql, ["To Do"]) == jql


# ---------- _project_key ----------

def test_project_key_from_jql_env(monkeypatch):
    monkeypatch.setenv(
        "JIRA_JQL", "project = SCRUM ORDER BY created DESC"
    )
    assert nlq._project_key() == "SCRUM"


def test_project_key_none_without_project(monkeypatch):
    monkeypatch.setenv("JIRA_JQL", "ORDER BY created DESC")
    assert nlq._project_key() is None


# ---------- _translate ----------

def test_translate_raises_when_llm_down(monkeypatch):
    monkeypatch.setattr(nlq, "_get_llm", lambda: None)
    with pytest.raises(RuntimeError, match="unreachable"):
        nlq._translate("show me bugs")


def test_translate_raises_on_invalid(monkeypatch):
    _llm(monkeypatch, "INVALID")
    with pytest.raises(RuntimeError, match="Can't translate"):
        nlq._translate("make me a sandwich")


def test_translate_strips_code_fences(monkeypatch):
    _llm(monkeypatch, '```\nproject = SCRUM\n```')
    monkeypatch.delenv("JIRA_JQL", raising=False)
    assert nlq._translate("bugs") == "project = SCRUM"


def test_translate_injects_project_before_order_by(monkeypatch):
    monkeypatch.setenv(
        "JIRA_JQL", "project = SCRUM ORDER BY created DESC"
    )
    _llm(monkeypatch, 'status = "To Do" ORDER BY created DESC')
    out = nlq._translate("todo tickets")
    assert out.startswith("project = SCRUM AND (")
    assert out.rstrip().endswith("ORDER BY created DESC")


def test_translate_rewrites_wrong_project(monkeypatch):
    """An 8B can hallucinate a project key — the configured one wins."""
    monkeypatch.setenv(
        "JIRA_JQL", "project = SCRUM ORDER BY created DESC"
    )
    _llm(monkeypatch, 'project = SCRM AND status = "To Do"')
    out = nlq._translate("todo tickets")
    assert "project = SCRUM" in out and "SCRM" not in out.replace(
        "SCRUM", ""
    )


def test_translate_normalizes_status_names(monkeypatch):
    monkeypatch.setenv("JIRA_JQL", "project = SCRUM")
    _llm(monkeypatch, "status = Todo")
    out = nlq._translate(
        "open work", statuses=["To Do", "In Progress"]
    )
    assert 'status = "To Do"' in out


# ---------- to_jql (validate retry) ----------

def test_to_jql_returns_first_when_valid(monkeypatch):
    monkeypatch.delenv("JIRA_JQL", raising=False)
    _llm(monkeypatch, "project = SCRUM")
    calls = []
    out = nlq.to_jql(
        "x", validate=lambda j: calls.append(j) or None
    )
    assert out == "project = SCRUM"
    assert calls == ["project = SCRUM"]


def test_to_jql_retries_once_on_rejection(monkeypatch):
    monkeypatch.delenv("JIRA_JQL", raising=False)
    llm = _llm(monkeypatch, "BROKEN JQL", "project = SCRUM")

    def _check(j):
        return "nope" if j == "BROKEN JQL" else None

    out = nlq.to_jql("x", validate=_check)
    assert out == "project = SCRUM"
    assert len(llm.prompts) == 2
    # the repair prompt shows the model its own rejected JQL
    assert "rejected" in llm.prompts[1].lower()
    assert "BROKEN JQL" in llm.prompts[1]


def test_to_jql_returns_repair_even_if_it_also_fails(monkeypatch):
    """One bounded retry — a second failure surfaces honestly instead
    of looping forever."""
    monkeypatch.delenv("JIRA_JQL", raising=False)
    _llm(monkeypatch, "BROKEN1", "BROKEN2")
    out = nlq.to_jql("x", validate=lambda j: "still bad")
    assert out == "BROKEN2"
