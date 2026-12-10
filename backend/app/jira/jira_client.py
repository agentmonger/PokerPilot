"""Real Jira Cloud REST client — stub for later.

When Jira credentials are provided, implement each method against
https://{domain}.atlassian.net/rest/api/3/ using basic auth
(email + API token). Keep the JiraClient protocol signature identical
so the agent code never changes.

Required env vars:
  JIRA_DOMAIN, JIRA_EMAIL, JIRA_API_TOKEN, JIRA_STORY_POINTS_FIELD
"""
from __future__ import annotations

from typing import Optional

from app.models import Ticket


class JiraRestClient:
    """TODO: implement against Jira Cloud REST API v3.

    - list_tickets  -> GET /rest/api/3/search?jql=project=SCRUM
    - get_ticket    -> GET /rest/api/3/issue/{key}
    - set_story_points -> PUT /rest/api/3/issue/{key} {"fields": {sp_field: points}}
    - add_comment   -> POST /rest/api/3/issue/{key}/comment
    - set_assignee  -> PUT /rest/api/3/issue/{key}/assignee
    """

    def __init__(self, domain: str, email: str, api_token: str,
                 story_points_field: str = "customfield_10016"):
        self._domain = domain
        self._email = email
        self._token = api_token
        self._sp_field = story_points_field
        raise NotImplementedError(
            "JiraRestClient is a stub. Provide JIRA_* env vars and implement "
            "REST calls, or keep using LocalTicketStore."
        )

    def list_tickets(self) -> list[Ticket]:
        raise NotImplementedError

    def get_ticket(self, key: str) -> Optional[Ticket]:
        raise NotImplementedError

    def set_story_points(self, key: str, points: float) -> Optional[Ticket]:
        raise NotImplementedError

    def add_comment(self, key: str, body: str) -> Optional[Ticket]:
        raise NotImplementedError

    def set_assignee(self, key: str, assignee: str) -> Optional[Ticket]:
        raise NotImplementedError
