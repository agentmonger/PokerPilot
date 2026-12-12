"""Jira payload → Ticket mapping — _to_ticket never hits the network,
so feed it raw issue dicts and check the extraction (incl. issuelinks)."""
from app.jira.jira_client import JiraRestClient


def _client() -> JiraRestClient:
    c = object.__new__(JiraRestClient)  # skip __init__ (needs Jira creds)
    c._sp_field = "customfield_10016"
    return c


def _issue(**fields) -> dict:
    base = {
        "summary": "The ticket",
        "description": None,
        "issuetype": {"name": "Story"},
        "status": {"name": "In Progress"},
        "assignee": None,
        "reporter": None,
        "labels": [],
        "comment": {"comments": []},
        "customfield_10016": None,
    }
    base.update(fields)
    return {"key": "SCRUM-1", "fields": base}


def test_no_links_gives_empty_list():
    t = _client()._to_ticket(_issue())
    assert t.links == []


def test_outward_link_maps_relation_key_summary_status():
    t = _client()._to_ticket(
        _issue(
            issuelinks=[
                {
                    "type": {
                        "name": "Blocks",
                        "outward": "blocks",
                        "inward": "is blocked by",
                    },
                    "outwardIssue": {
                        "key": "SCRUM-9",
                        "fields": {
                            "summary": "Auth service upgrade",
                            "status": {"name": "In Progress"},
                        },
                    },
                }
            ]
        )
    )
    assert len(t.links) == 1
    l = t.links[0]
    assert l.relation == "blocks"
    assert l.key == "SCRUM-9"
    assert l.summary == "Auth service upgrade"
    assert l.status == "In Progress"


def test_inward_link_uses_inward_phrasing():
    t = _client()._to_ticket(
        _issue(
            issuelinks=[
                {
                    "type": {
                        "name": "Blocks",
                        "outward": "blocks",
                        "inward": "is blocked by",
                    },
                    "inwardIssue": {
                        "key": "SCRUM-3",
                        "fields": {
                            "summary": "DB migration",
                            "status": {"name": "Done"},
                        },
                    },
                }
            ]
        )
    )
    l = t.links[0]
    assert l.relation == "is blocked by"
    assert l.key == "SCRUM-3"


def test_multiple_links_all_mapped():
    links = [
        {
            "type": {"name": "Relates", "outward": "relates to"},
            "outwardIssue": {
                "key": f"SCRUM-{i}",
                "fields": {"summary": f"T{i}", "status": {"name": "To Do"}},
            },
        }
        for i in range(3)
    ]
    t = _client()._to_ticket(_issue(issuelinks=links))
    assert [l.key for l in t.links] == ["SCRUM-0", "SCRUM-1", "SCRUM-2"]
