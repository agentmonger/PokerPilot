"""Jira payload → Ticket mapping — _to_ticket never hits the network,
so feed it raw issue dicts and check the extraction (incl. issuelinks)."""
from app.jira.jira_client import JiraRestClient


def _client() -> JiraRestClient:
    c = object.__new__(JiraRestClient)  # skip __init__ (needs Jira creds)
    c._base = "https://test.atlassian.net"
    c._sp_field = "customfield_10016"
    # pre-seed the /field map — _field_names() would hit the network
    c._field_name_map = {
        "customfield_10016": "Story point estimate",
        "customfield_10034": "Acceptance Criteria",
        "priority": "Priority",
        "project": "Project",
        "worklog": "Log work",
    }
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


def test_custom_field_lands_in_extra_by_display_name():
    t = _client()._to_ticket(
        _issue(
            customfield_10034={
                "type": "doc",
                "version": 1,
                "content": [
                    {
                        "type": "paragraph",
                        "content": [
                            {"type": "text", "text": "User can log out"}
                        ],
                    }
                ],
            }
        )
    )
    assert t.extra.get("Acceptance Criteria") == "User can log out"


def test_standard_option_fields_render_their_value():
    t = _client()._to_ticket(
        _issue(
            priority={"name": "High"},
            project={"key": "SCRUM", "name": "Scrum"},
        )
    )
    assert t.extra.get("Priority") == "High"
    assert t.extra.get("Project") == "Scrum"


def test_empty_and_unmapped_fields_stay_out():
    t = _client()._to_ticket(
        _issue(
            customfield_99999="secret",          # no name — skipped
            worklog={"total": 3},                # noise — skipped
            customfield_10034=None,              # empty — skipped
            customfield_10016=5,                 # SP field — mapped, not extra
        )
    )
    assert "secret" not in t.extra.values()
    assert "Log work" not in t.extra
    assert "Acceptance Criteria" not in t.extra
    assert "Story point estimate" not in t.extra
