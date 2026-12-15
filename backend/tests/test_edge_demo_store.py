"""Edge suite — DemoStore's JQL-lite: the demo board must filter like
Jira well enough to feel real, and stay forgiving on clauses it can't
parse (a demo should never show an empty board over a typo)."""
from app.jira.demo_store import DemoStore


def _store() -> DemoStore:
    return DemoStore()


def test_no_query_returns_full_board():
    assert len(_store().list_tickets()) == 10


def test_project_clause():
    keys = [t.key for t in _store().list_tickets("project = DEMO")]
    assert len(keys) == 10
    assert _store().list_tickets("project = OTHER") == []


def test_key_clause():
    out = _store().list_tickets("key = DEMO-3")
    assert [t.key for t in out] == ["DEMO-3"]


def test_status_clause():
    keys = {t.key for t in _store().list_tickets('status = "In Progress"')}
    assert keys == {"DEMO-3", "DEMO-10"}


def test_issuetype_and_type_alias():
    bugs = {t.key for t in _store().list_tickets("issuetype = Bug")}
    assert bugs == {"DEMO-3", "DEMO-8"}
    assert bugs == {
        t.key for t in _store().list_tickets("type = Bug")
    }


def test_labels_clause():
    keys = [t.key for t in _store().list_tickets("labels = auth")]
    assert keys == ["DEMO-1"]


def test_assignee_clause():
    keys = {t.key for t in _store().list_tickets('assignee = "Maya"')}
    assert keys == {"DEMO-1", "DEMO-7", "DEMO-10"}


def test_summary_text_search():
    keys = {
        t.key for t in _store().list_tickets('summary ~ "search"')
    }
    assert keys == {"DEMO-3", "DEMO-6"}


def test_text_search_covers_description():
    # "avatar" appears in DEMO-8's summary and DEMO-10's description
    keys = {t.key for t in _store().list_tickets('text ~ "avatar"')}
    assert "DEMO-8" in keys and "DEMO-10" in keys


def test_in_clause():
    keys = {
        t.key
        for t in _store().list_tickets("key in (DEMO-1, DEMO-2)")
    }
    assert keys == {"DEMO-1", "DEMO-2"}


def test_and_combines_clauses():
    keys = {
        t.key
        for t in _store().list_tickets(
            "project = DEMO AND issuetype = Bug"
        )
    }
    assert keys == {"DEMO-3", "DEMO-8"}


def test_or_binds_looser_than_and():
    keys = {
        t.key
        for t in _store().list_tickets(
            "issuetype = Bug OR issuetype = Spike"
        )
    }
    assert keys == {"DEMO-3", "DEMO-8", "DEMO-6"}


def test_order_by_ignored():
    assert len(_store().list_tickets("project = DEMO ORDER BY created DESC")) == 10


def test_unknown_clause_is_forgiving():
    """Unparseable JQL must not hide the board in demo mode."""
    assert len(_store().list_tickets("gibberish >><<")) == 10


def test_update_field_summary_and_labels():
    s = _store()
    assert s.update_field("DEMO-1", "summary", "  New title  ")
    assert s.get_ticket("DEMO-1").summary == "New title"
    # labels union — same merge semantics as the real client
    assert s.update_field("DEMO-1", "labels", "new-label, auth")
    assert set(s.get_ticket("DEMO-1").labels) == {
        "auth", "mvp", "new-label",
    }


def test_update_field_rejects_unknown_field_and_key():
    s = _store()
    assert not s.update_field("DEMO-1", "priority", "High")
    assert not s.update_field("NOPE-9", "summary", "x")


def test_list_tickets_returns_copies():
    """Mutating a listed ticket must not corrupt the board."""
    s = _store()
    t = s.list_tickets()[0]
    t.summary = "hacked"
    assert s.get_ticket(t.key).summary != "hacked"


def test_create_issue_mints_next_demo_key():
    s = _store()
    t = s.create_issue("Spike: rate limiting", "research buckets", "Story")
    assert t.key.startswith("DEMO-")
    assert t.summary == "Spike: rate limiting"
    assert t.type.value == "Story"
    # it's a real board member now — searchable, gettable
    assert s.get_ticket(t.key).description == "research buckets"
    assert any(x.key == t.key for x in s.list_tickets())


def test_create_issue_keys_never_collide():
    s = _store()
    a = s.create_issue("A", "", "Task")
    b = s.create_issue("B", "", "Bug")
    assert a.key != b.key
    assert b.type.value == "Bug"
