# Copyright (C) 2026 PokerPilot contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Real Jira Cloud REST implementation of the JiraClient protocol.

main.py requires JIRA_DOMAIN in backend/.env — no local fallback.
Uses basic auth (email + API token)
and Jira REST API v3. Descriptions/comments come back as Atlassian
Document Format — flattened to plain text on read, wrapped back on write.
"""
from __future__ import annotations

import logging
import os
import re
from typing import Optional

import requests

from app.models import LinkedTicket, Ticket, TicketStatus, TicketType

log = logging.getLogger(__name__)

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


def _field_to_text(v) -> str:
    """Render one Jira field value as short display text — values arrive
    as strings, ADF docs, option objects ({value}/{name}), user objects
    ({displayName}), numbers, or lists of those."""
    if v is None:
        return ""
    if isinstance(v, str):
        return v.strip()
    if isinstance(v, (int, float)):
        return str(v)
    if isinstance(v, dict):
        if "content" in v:  # ADF doc (descriptions, rich custom fields)
            return _adf_to_text(v).strip()
        for k in ("value", "name", "displayName", "label", "key"):
            if v.get(k):
                return str(v[k])
        return ""
    if isinstance(v, list):
        return ", ".join(t for t in (_field_to_text(i) for i in v) if t)
    return ""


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
        self._field_name_map: Optional[dict[str, str]] = None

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
        # *all = every field this Jira exposes — custom fields differ per
        # project/issue-type, so the only generic way to see them is to
        # ask for everything and let _to_ticket skip what it knows
        return "*all"

    # fields already mapped onto Ticket (or noise never worth showing)
    _CORE_FIELDS = {
        "summary", "description", "issuetype", "status", "assignee",
        "reporter", "labels", "comment", "issuelinks", "attachment",
        "worklog", "timetracking", "votes", "watches", "workratio",
        "security", "lastViewed", "subtasks",
    }

    def _field_names(self) -> dict[str, str]:
        # field-id -> human name ("customfield_10034" -> "Acceptance
        # Criteria"). Fetched once; per-project fields differ, so the
        # only generic way to label extras is to ask Jira itself
        if self._field_name_map is None:
            try:
                data = self._req("GET", "/field").json()
                self._field_name_map = {
                    f["id"]: f["name"] for f in data
                }
            except Exception:
                self._field_name_map = {}
        return self._field_name_map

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
            url=f"{self._base}/browse/{issue['key']}",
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
            extra=self._extras(f),
        )

    def _extras(self, f: dict) -> dict[str, str]:
        """Everything Jira returned that we didn't explicitly map —
        acceptance criteria, priority, project, sprint, per-project
        custom fields. Labeled via /field metadata; anything that won't
        render to text is dropped."""
        skip = self._CORE_FIELDS | {self._sp_field}
        names = self._field_names()
        out: dict[str, str] = {}
        for fid, val in sorted(f.items()):
            if fid in skip or val in (None, "", [], {}):
                continue
            name = names.get(fid)
            if not name:
                continue
            text = _field_to_text(val)
            if text:
                out[name] = text[:500]
        return out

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

    def update_field(self, key: str, field: str, value: str) -> bool:
        """Write one SM-approved field edit. Whitelisted shapes only —
        wrong value types (ADF for description, list for labels) would
        silently corrupt the issue."""
        try:
            if field == "description":
                payload = _text_to_adf(value)
            elif field == "labels":
                # PUT labels replaces the whole list — merge so an
                # "add a label" suggestion can't wipe existing ones
                cur = self.get_ticket(key)
                existing = set(cur.labels if cur else [])
                new = {
                    s.strip() for s in value.split(",") if s.strip()
                }
                payload = sorted(existing | new)
            elif field == "summary":
                payload = value.strip()
            else:
                return False
            self._req(
                "PUT", f"/issue/{key}", json={"fields": {field: payload}}
            )
            return True
        except Exception as e:
            # never fail silently — the SM's Apply reported "could not
            # write" in the room, the reason lives here
            log.warning("update_field(%s, %s) failed: %s", key, field, e)
            return False

    def add_comment(self, key: str, body: str) -> Optional[Ticket]:
        self._req(
            "POST", f"/issue/{key}/comment",
            json={"body": _text_to_adf(body)},
        )
        return self.get_ticket(key)

    def create_issue(
        self, summary: str, description: str, issue_type: str
    ) -> Optional[Ticket]:
        """File a new issue in the configured project. The project key
        comes from the JQL (project = X) — without it there's nowhere
        to file, so return None rather than guess."""
        project = self.project_key()
        if not project:
            log.warning("create_issue: no project key in JQL %r",
                        self._jql)
            return None
        fields: dict = {
            "project": {"key": project},
            "summary": summary.strip(),
            "issuetype": {"name": issue_type or "Task"},
        }
        if (description or "").strip():
            fields["description"] = _text_to_adf(description)
        try:
            resp = self._req("POST", "/issue", json={"fields": fields})
            return self.get_ticket(resp.json()["key"])
        except Exception as e:
            log.warning("create_issue(%r) failed: %s", summary[:60], e)
            return None
