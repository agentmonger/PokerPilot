"""Edge suite — Jira REST helpers that never touch the network:
ADF flattening/wrapping, field-value rendering, project-key parsing,
update_field payload shapes, and the /search/jql -> /search fallback."""
from types import SimpleNamespace

import pytest
import requests

from app.jira.jira_client import (
    JiraRestClient,
    _adf_to_text,
    _field_to_text,
    _text_to_adf,
)
from app.models import Ticket


def _client() -> JiraRestClient:
    """Offline client — bypasses __init__ (which would call Jira)."""
    c = object.__new__(JiraRestClient)
    c._base = "https://x.atlassian.net"
    c._auth = ("e", "t")
    c._jql = "project = SCRUM ORDER BY created DESC"
    c._sp_field = "customfield_10016"
    c._statuses = None
    c._field_name_map = {}
    return c


# ---------- _adf_to_text ----------

def test_adf_flattens_paragraphs_to_lines():
    doc = {
        "type": "doc",
        "content": [
            {
                "type": "paragraph",
                "content": [{"type": "text", "text": "first"}],
            },
            {
                "type": "paragraph",
                "content": [{"type": "text", "text": "second"}],
            },
        ],
    }
    assert _adf_to_text(doc) == "first\nsecond\n"


def test_adf_handles_headings_lists_and_garbage():
    doc = {
        "type": "doc",
        "content": [
            {
                "type": "heading",
                "content": [{"type": "text", "text": "Title"}],
            },
            {
                "type": "listItem",
                "content": [{"type": "text", "text": "item"}],
            },
        ],
    }
    out = _adf_to_text(doc)
    assert "Title" in out and "item" in out
    assert _adf_to_text(None) == ""
    assert _adf_to_text("plain string") == ""


# ---------- _field_to_text ----------

def test_field_to_text_scalars():
    assert _field_to_text("hi") == "hi"
    assert _field_to_text(5) == "5"
    assert _field_to_text(None) == ""


def test_field_to_text_objects():
    assert _field_to_text({"value": "High"}) == "High"
    assert _field_to_text({"displayName": "Jon"}) == "Jon"
    assert _field_to_text({"name": "Sprint 12"}) == "Sprint 12"
    assert _field_to_text({"unknown": "shape"}) == ""


def test_field_to_text_adf_and_lists():
    adf = {
        "content": [
            {
                "type": "paragraph",
                "content": [{"type": "text", "text": "rich"}],
            }
        ]
    }
    assert _field_to_text(adf) == "rich"
    assert _field_to_text(["a", "b", None]) == "a, b"


# ---------- _text_to_adf ----------

def test_text_to_adf_one_paragraph_per_line():
    doc = _text_to_adf("line one\n\nline three")
    assert doc["type"] == "doc" and doc["version"] == 1
    paras = doc["content"]
    assert len(paras) == 3
    assert paras[0]["content"] == [{"type": "text", "text": "line one"}]
    assert paras[1]["content"] == []  # blank line stays blank


# ---------- project_key ----------

def test_project_key_parses_configured_jql():
    assert _client().project_key() == "SCRUM"


def test_project_key_none_without_project():
    c = _client()
    c._jql = "ORDER BY created DESC"
    assert c.project_key() is None


# ---------- update_field ----------

def test_update_field_description_wraps_adf():
    c = _client()
    sent = []
    c._req = lambda m, p, **kw: (
        sent.append((m, p, kw)),
        SimpleNamespace(json=lambda: {}),
    )[1]
    assert c.update_field("K-1", "description", "new text")
    _, path, kw = sent[-1]
    assert path == "/issue/K-1"
    body = kw["json"]["fields"]["description"]
    assert body["type"] == "doc"


def test_update_field_labels_merges_existing():
    c = _client()
    c.get_ticket = lambda k: Ticket(
        key=k, summary="s", labels=["keep"]
    )
    sent = []
    c._req = lambda m, p, **kw: (
        sent.append((m, p, kw)),
        SimpleNamespace(json=lambda: {}),
    )[1]
    assert c.update_field("K-1", "labels", "new, keep")
    payload = sent[-1][2]["json"]["fields"]["labels"]
    assert payload == ["keep", "new"]  # sorted union — PUT replaces


def test_update_field_summary_strips():
    c = _client()
    sent = []
    c._req = lambda m, p, **kw: (
        sent.append((m, p, kw)),
        SimpleNamespace(json=lambda: {}),
    )[1]
    assert c.update_field("K-1", "summary", "  padded  ")
    assert sent[-1][2]["json"]["fields"]["summary"] == "padded"


def test_update_field_unknown_field_no_request():
    c = _client()
    sent = []
    c._req = lambda m, p, **kw: sent.append((m, p, kw))
    assert not c.update_field("K-1", "assignee", "maya")
    assert sent == []  # whitelist — no write ever attempted


def test_update_field_req_failure_returns_false():
    c = _client()

    def _boom(m, p, **kw):
        raise requests.ConnectionError("down")

    c._req = _boom
    assert not c.update_field("K-1", "summary", "x")


# ---------- list_tickets search fallback ----------

def _http_error(status: int) -> requests.HTTPError:
    e = requests.HTTPError(f"{status}")
    e.response = SimpleNamespace(status_code=status)
    return e


def test_list_tickets_falls_back_on_gone_endpoint():
    """The new /search/jql is gone on some sites (404/410) — only then
    fall back to the deprecated /search."""
    c = _client()
    calls = []

    def _req(m, p, **kw):
        calls.append(p)
        if p == "/search/jql":
            raise _http_error(404)
        return SimpleNamespace(json=lambda: {"issues": []})

    c._req = _req
    assert c.list_tickets("project = X") == []
    assert calls == ["/search/jql", "/search"]


def test_list_tickets_bad_jql_surfaces_error():
    """A 400 is bad JQL, not a missing endpoint — Jira's message must
    reach the SM instead of silently trying the old route."""
    c = _client()

    def _req(m, p, **kw):
        raise _http_error(400)

    c._req = _req
    with pytest.raises(requests.HTTPError):
        c.list_tickets("not = = jql")


def test_to_ticket_builds_browse_url():
    """Tickets carry their Jira browse link — the UI turns the key
    into a jump target; demo tickets leave url unset."""
    c = _client()
    t = c._to_ticket(
        {
            "key": "PROJ-42",
            "fields": {"summary": "s", "status": {"name": "In Progress"}},
        }
    )
    assert t.url == "https://x.atlassian.net/browse/PROJ-42"


def test_ticket_url_defaults_to_none():
    """Demo-store tickets don't set url — the UI must not link them."""
    assert Ticket(key="D-1", summary="s").url is None
