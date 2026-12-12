"""Real Jira Cloud REST implementation of the JiraClient protocol.

main.py requires JIRA_DOMAIN in backend/.env — no local fallback.
Uses basic auth (email + API token)
and Jira REST API v3. Descriptions/comments come back as Atlassian
Document Format — flattened to plain text on read, wrapped back on write.
"""
from __future__ import annotations

import os
import re
from typing import Optional

import requests

from app.models import LinkedTicket, Ticket, TicketStatus, TicketType

_TYPE_MAP = {t.value.lower(): t for t in TicketType}
_STATUS_MAP = {s.value.lower(): s for s in TicketStatus}
_SP_NAMES = {"story points", "story point estimate"}


def _adf_to_text(node) -> str:
    """Flatten an ADF node to plain text (paragraphs become newlines)."""
    if not isinstance(node, dict):
        return ""
    if node.get("type") == "text":
        return node.get("text", "")
    parts = "".join(_adf_to_text(c) for c in node.get("content") or [])
    if node.get("type") in ("paragraph", "heading", "listItem"):
        return parts + "\n"
    return parts


def _text_to_adf(text: str) -> dict:
    """Wrap plain text into a minimal ADF document (one para per line)."""
    return {
        "type": "doc",
        "version": 1,
        "content": [
            {
                "type": "paragraph",
                "content": [{"type": "text", "text": line}] if line else [],
            }
            for line in text.split("\n")
        ],
    }


class JiraRestClient:
    """JiraClient backed by a real Jira Cloud site."""

    def __init__(self):
        domain = os.environ["JIRA_DOMAIN"].strip().removeprefix("https://").removesuffix("/")
        self._base = f"https://{domain}"
        self._auth = (os.environ["JIRA_EMAIL"], os.environ["JIRA_API_TOKEN"])
        self._jql = os.getenv("JIRA_JQL", "ORDER BY created DESC")
        self._sp_field = os.getenv("JIRA_STORY_POINTS_FIELD") or self._detect_sp_field()
        self._statuses: Optional[list[str]] = None

    def project_key(self) -> Optional[str]:
        """Project key parsed from the configured JQL (e.g. 'SCRUM')."""
        m = re.search(r'project\s*=\s*"?(\w+)"?', self._jql, re.I)
        return m.group(1) if m else None

    def list_statuses(self) -> list[str]:
        """Status names configured on this project — cached; they rarely
        change. Used to teach the NL->JQL translator real names."""
        if self._statuses is None:
            key = self.project_key()
            if not key:
                self._statuses = []
                return self._statuses
            data = self._req("GET", f"/project/{key}/statuses").json()
            self._statuses = sorted(
                {s["name"] for it in data for s in it["statuses"]}
            )
        return self._statuses

    # ---------- http helpers ----------

    def _req(self, method: str, path: str, **kw) -> requests.Response:
        r = requests.request(
            method,
            f"{self._base}/rest/api/3{path}",
            auth=self._auth,
            timeout=15,
            **kw,
        )
        r.raise_for_status()
        return r

    def _detect_sp_field(self) -> Optional[str]:
        """Find the story-points custom field by name — its id differs
        across Jira instances (usually customfield_10016)."""
        for f in self._req("GET", "/field").json():
            if f["name"].lower() in _SP_NAMES:
                return f["id"]
        return None

    def _fields(self) -> str:
        fields = (
            "summary,description,issuetype,status,assignee,reporter,"
            "labels,comment,issuelinks"
        )
        return f"{fields},{self._sp_field}" if self._sp_field else fields

    # ---------- mapping ----------

    def _to_ticket(self, issue: dict) -> Ticket:
        f = issue["fields"]
        type_name = (f.get("issuetype") or {}).get("name", "Story")
        status_name = (f.get("status") or {}).get("name", "Backlog")
        comments = [
            _adf_to_text(c.get("body")).strip()
            for c in (f.get("comment") or {}).get("comments") or []
        ]
        links = []
        for link in f.get("issuelinks") or []:
            lt = link.get("type") or {}
            # a link points outward XOR inward — the label flips with it
            if other := link.get("outwardIssue"):
                relation = lt.get("outward", "relates to")
            else:
                other = link.get("inwardIssue")
                relation = lt.get("inward", "relates to")
            if not other:
                continue
            of = other.get("fields") or {}
            links.append(
                LinkedTicket(
                    relation=relation,
                    key=other.get("key", ""),
                    summary=of.get("summary") or "",
                    status=(of.get("status") or {}).get("name", ""),
                )
            )
        return Ticket(
            key=issue["key"],
            summary=f.get("summary") or "",
            description=_adf_to_text(f.get("description")).strip(),
            type=_TYPE_MAP.get(type_name.lower(), TicketType.STORY),
            status=_STATUS_MAP.get(status_name.lower(), TicketStatus.BACKLOG),
            assignee=(f.get("assignee") or {}).get("displayName"),
            reporter=(f.get("reporter") or {}).get("displayName"),
            story_points=(
                f.get(self._sp_field) if self._sp_field else None
            ),
            labels=f.get("labels") or [],
            comments=[c for c in comments if c],
            links=links,
        )

    # ---------- JiraClient interface ----------

    def list_tickets(self, query: Optional[str] = None) -> list[Ticket]:
        """`query` is raw JQL from the UI (preset or free-text)."""
        params = {
            "jql": query or self._jql,
            "maxResults": 50,
            "fields": self._fields(),
        }
        # /search/jql is the current endpoint; /search is deprecated but
        # kept as fallback only when the endpoint itself is gone (404/410)
        # — a 400 means bad JQL and should surface Jira's real error
        try:
            data = self._req("GET", "/search/jql", params=params).json()
        except requests.HTTPError as e:
            if e.response is None or e.response.status_code not in (404, 410):
                raise
            data = self._req("GET", "/search", params=params).json()
        return [self._to_ticket(i) for i in data.get("issues", [])]

    def get_ticket(self, key: str) -> Optional[Ticket]:
        try:
            issue = self._req(
                "GET", f"/issue/{key}", params={"fields": self._fields()}
            ).json()
        except requests.HTTPError as e:
            if e.response is not None and e.response.status_code == 404:
                return None
            raise
        return self._to_ticket(issue)

    def set_story_points(self, key: str, points: float) -> Optional[Ticket]:
        if not self._sp_field:
            return None
        self._req(
            "PUT", f"/issue/{key}",
            json={"fields": {self._sp_field: points}},
        )
        return self.get_ticket(key)

    def add_comment(self, key: str, body: str) -> Optional[Ticket]:
        self._req(
            "POST", f"/issue/{key}/comment",
            json={"body": _text_to_adf(body)},
        )
        return self.get_ticket(key)

    def set_assignee(self, key: str, assignee: str) -> Optional[Ticket]:
        users = self._req(
            "GET", "/user/search", params={"query": assignee}
        ).json()
        if not users:
            return None
        self._req(
            "PUT", f"/issue/{key}/assignee",
            json={"accountId": users[0]["accountId"]},
        )
        return self.get_ticket(key)
