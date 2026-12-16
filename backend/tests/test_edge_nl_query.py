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


@pytest.fixture(autouse=True)
def _clear_cache():
    """The translation cache is module state — never let one test's
    answer feed the next."""
    nlq._CACHE.clear()
    yield
    nlq._CACHE.clear()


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


def test_placeholder_project_clause_is_stripped(monkeypatch):
    """No configured project + a hallucinated `project = "project
    name"` — a clause that can only produce empty boards."""
    monkeypatch.delenv("JIRA_JQL", raising=False)
    _llm(
        monkeypatch,
        'project = "project name" AND status = "To Do"',
    )
    out = nlq.to_jql("open tickets")
    assert out == 'status = "To Do"'


def test_invented_uppercase_project_key_is_kept(monkeypatch):
    """DEMO / FOO-shaped keys look like real Jira projects — without a
    configured scope they stay; only obvious placeholders are cut."""
    monkeypatch.delenv("JIRA_JQL", raising=False)
    _llm(monkeypatch, "project = DEMO AND issuetype = Story")
    out = nlq.to_jql("stories in the demo project")
    assert out == "project = DEMO AND issuetype = Story"


def test_person_placeholder_clauses_are_stripped(monkeypatch):
    """`assignee = "name"` is the same hallucination as `project =
    "project name"` — a literal placeholder that matches nobody."""
    monkeypatch.delenv("JIRA_JQL", raising=False)
    _llm(
        monkeypatch,
        'status = "To Do" AND (assignee = "name" OR '
        'reporter = "name") AND "Story point estimate" IS EMPTY',
    )
    out = nlq.to_jql("get opne tikets")
    assert out == 'status = "To Do" AND "Story point estimate" IS EMPTY'


def test_invalid_gets_one_lenient_retry(monkeypatch):
    """A typo'd request makes small models declare INVALID — retry
    once asked to interpret loosely before erroring the SM."""
    monkeypatch.delenv("JIRA_JQL", raising=False)
    llm = _llm(monkeypatch, "INVALID", 'status = "To Do"')
    out = nlq.to_jql("open tikates")
    assert out == 'status = "To Do"'
    assert len(llm.prompts) == 2
    assert "spelling" in llm.prompts[1]


def test_unmutated_empty_is_kept_without_retry(monkeypatch):
    """A faithful translation that matches nothing stays empty — an
    honest zero must not burn a corrective turn second-guessing."""
    monkeypatch.delenv("JIRA_JQL", raising=False)
    llm = _llm(monkeypatch, 'status = "To Do"')
    out = nlq.to_jql(
        "open tickets", validate=lambda j: "matched no tickets"
    )
    assert out == 'status = "To Do"'
    assert len(llm.prompts) == 1


def test_mutated_empty_still_retries(monkeypatch):
    """An empty board on an answer enforcement had to fix smells like
    a hallucinated clause — that one IS worth a corrective turn."""
    monkeypatch.delenv("JIRA_JQL", raising=False)
    llm = _llm(
        monkeypatch,
        'project = "project name" AND status = "To Do"',
        'status = "To Do"',
    )
    out = nlq.to_jql(
        "open tickets", validate=lambda j: "matched no tickets"
    )
    assert out == 'status = "To Do"'
    assert len(llm.prompts) == 2


def test_leniency_then_empty_uses_its_own_mutation(monkeypatch):
    """INVALID → leniency success → empty board: the retry's own flag
    drives the keep/retry call (the first attempt set none)."""
    monkeypatch.delenv("JIRA_JQL", raising=False)
    _llm(monkeypatch, "INVALID", 'status = "To Do"')
    out = nlq.to_jql(
        "open tikates", validate=lambda j: "matched no tickets"
    )
    assert out == 'status = "To Do"'


def test_invalid_twice_raises_with_the_original_text(monkeypatch):
    """When both shots declare INVALID the SM's error shows their own
    words — not the augmented retry prompt."""
    monkeypatch.delenv("JIRA_JQL", raising=False)
    _llm(monkeypatch, "INVALID", "INVALID")
    with pytest.raises(RuntimeError) as e:
        nlq.to_jql("open tikates")
    assert "open tikates" in str(e.value)
    assert "spelling" not in str(e.value)


# ---------- translation cache ----------

def test_identical_query_served_from_cache(monkeypatch):
    """Second identical ask costs zero model turns."""
    monkeypatch.delenv("JIRA_JQL", raising=False)
    llm = _llm(monkeypatch, 'status = "To Do"')
    assert nlq.to_jql("open tickets") == 'status = "To Do"'
    assert nlq.to_jql("open tickets") == 'status = "To Do"'
    assert len(llm.prompts) == 1


def test_normalization_hits_cache(monkeypatch):
    """Case/whitespace differences resolve to the same cached answer."""
    monkeypatch.delenv("JIRA_JQL", raising=False)
    llm = _llm(monkeypatch, 'status = "To Do"')
    nlq.to_jql("open tickets")
    assert nlq.to_jql("Open   TICKETS") == 'status = "To Do"'
    assert len(llm.prompts) == 1


def test_failures_are_not_cached(monkeypatch):
    """An INVALID raise leaves no trace — the next ask retries the
    model instead of serving a remembered failure."""
    monkeypatch.delenv("JIRA_JQL", raising=False)
    llm = _llm(monkeypatch, "INVALID", "INVALID", "INVALID", "INVALID")
    for _ in range(2):
        with pytest.raises(RuntimeError):
            nlq.to_jql("junk")
    assert len(llm.prompts) == 4


def test_new_statuses_change_the_fingerprint(monkeypatch):
    """A different status vocabulary means a different cache entry —
    stale JQL can't cross a config change."""
    monkeypatch.delenv("JIRA_JQL", raising=False)
    llm = _llm(monkeypatch, 'status = "To Do"', 'status = "Open"')
    assert nlq.to_jql("x", statuses=["To Do"]) == 'status = "To Do"'
    assert nlq.to_jql("x", statuses=["Open"]) == 'status = "Open"'
    assert len(llm.prompts) == 2
