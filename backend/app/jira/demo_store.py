# Copyright (C) 2026 PokerPilot contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""DemoStore — in-memory JiraClient for DEMO_MODE.

Serves a canned backlog so anyone can try PokerPilot (or record a demo
video) without Jira credentials or real company data on screen. All
writes (story points, comments, field edits, assignee) are kept in
memory, so a demo session behaves exactly like the real thing until the
backend restarts.

JQL support is intentionally light: `project`, `key`, `status`,
`issuetype`/`type`, `labels`, `assignee`, `text ~`, `summary ~`,
`description ~`, `in (...)`, `AND`/`OR`, `ORDER BY` ignored. Anything
unparseable returns the whole board — a demo should be forgiving.
"""
from __future__ import annotations

import copy
import re
from typing import Optional

from app.models import LinkedTicket, Ticket, TicketStatus, TicketType


def _tickets() -> list[Ticket]:
    """The canned board — one factory call = one clean snapshot."""
    return [
        Ticket(
            key="DEMO-1",
            summary="As a user, I can sign in with SSO",
            description=(
                "Support SAML/OIDC login so enterprise customers can use "
                "their identity provider.\n\nAC: login button on landing "
                "page; redirects back to the session the user came from."
            ),
            type=TicketType.STORY,
            status=TicketStatus.REFINEMENT,
            assignee="Maya",
            reporter="Jon",
            labels=["auth", "mvp"],
            comments=[
                "Security team wants SAML first, OIDC can follow.",
                "Check whether the session cookie survives the redirect.",
            ],
            extra={
                "Priority": "High",
                "Acceptance Criteria": "SSO login + return-to-session",
            },
        ),
        Ticket(
            key="DEMO-2",
            summary="Cart survives page refresh and device switch",
            description=(
                "Persist the shopping cart server-side so a refresh or a "
                "login on another device restores it."
            ),
            type=TicketType.STORY,
            status=TicketStatus.TO_DO,
            labels=["checkout"],
            sprint="Sprint 12",
            extra={"Priority": "Medium"},
        ),
        Ticket(
            key="DEMO-3",
            summary="Search results go stale after each deploy",
            description=(
                "For ~2 minutes after every deploy the index serves empty "
                "results. Probably the warmup job racing the rollout."
            ),
            type=TicketType.BUG,
            status=TicketStatus.IN_PROGRESS,
            assignee="Pri",
            labels=["search", "production"],
            comments=["Reproduced on staging — happens only with >1 replica."],
            links=[
                LinkedTicket(
                    relation="is blocked by",
                    key="DEMO-7",
                    summary="Rate-limit public API endpoints",
                    status="To Do",
                )
            ],
            extra={"Priority": "High", "Regression": "yes"},
        ),
        Ticket(
            key="DEMO-4",
            summary="CI pipeline for integration tests",
            description=(
                "Run pytest + vitest + tsc on every PR; block merge on "
                "failure."
            ),
            type=TicketType.TASK,
            status=TicketStatus.IN_REVIEW,
            assignee="Jon",
            labels=["infra"],
            extra={"Priority": "Medium"},
        ),
        Ticket(
            key="DEMO-5",
            summary="Push notifications for order status",
            description=(
                "Notify on confirmed / shipped / delivered. Web push only "
                "for v1; native later."
            ),
            type=TicketType.STORY,
            status=TicketStatus.BACKLOG,
            labels=["notifications"],
            extra={
                "Priority": "Low",
                "Acceptance Criteria": "Opt-in toggle in settings",
            },
        ),
        Ticket(
            key="DEMO-6",
            summary="Spike: evaluate vector DBs for semantic search",
            description=(
                "Compare pgvector vs Qdrant vs Weaviate on our catalog "
                "size. Deliverable: one-page recommendation."
            ),
            type=TicketType.SPIKE,
            status=TicketStatus.REFINEMENT,
            labels=["search", "spike"],
            comments=["Timebox to 2 days — this is research, not a build."],
            extra={"Priority": "Medium"},
        ),
        Ticket(
            key="DEMO-7",
            summary="Rate-limit public API endpoints",
            description=(
                "Token bucket per API key; 429 with Retry-After. Blocks "
                "the stale-search bug's permanent fix."
            ),
            type=TicketType.STORY,
            status=TicketStatus.TO_DO,
            assignee="Maya",
            labels=["api", "security"],
            links=[
                LinkedTicket(
                    relation="blocks",
                    key="DEMO-3",
                    summary="Search results go stale after each deploy",
                    status="In Progress",
                )
            ],
            extra={"Priority": "High"},
        ),
        Ticket(
            key="DEMO-8",
            summary="Avatar upload fails silently on Safari",
            description="HEIC files over 4 MB never finish — no error shown.",
            type=TicketType.BUG,
            status=TicketStatus.DONE,
            assignee="Pri",
            story_points=3.0,
            labels=["frontend"],
            comments=["Fixed by transcoding to JPEG before upload."],
            extra={"Priority": "Medium"},
        ),
        Ticket(
            key="DEMO-9",
            summary="Export sprint board to CSV",
            description="One-click export: key, summary, status, points.",
            type=TicketType.STORY,
            status=TicketStatus.DONE,
            assignee="Jon",
            story_points=5.0,
            labels=["reporting"],
            extra={"Priority": "Low"},
        ),
        Ticket(
            key="DEMO-10",
            summary="Migration: add avatar_url to users table",
            description="Alembic migration + backfill for existing users.",
            type=TicketType.SUB_TASK,
            status=TicketStatus.IN_PROGRESS,
            assignee="Maya",
            labels=["db"],
            extra={"Priority": "Medium"},
        ),
    ]


class DemoStore:
    """JiraClient protocol backed by the canned DEMO project."""

    def __init__(self, tickets: Optional[list[Ticket]] = None):
        self._tickets = {t.key: t for t in (tickets or _tickets())}

    # ---------- JQL-lite ----------

    def _matches(self, ticket: Ticket, query: str) -> bool:
        """Best-effort JQL filtering. AND/OR split, a handful of clause
        types; unknown clauses match everything (forgiving demo)."""
        if not query or not query.strip():
            return True
        q = re.sub(r"order\s+by\s+.+$", "", query, flags=re.I).strip()
        if not q:
            return True
        # OR has lower precedence — any group of ANDs matching is enough
        for group in re.split(r"\s+or\s+", q, flags=re.I):
            clauses = re.split(r"\s+and\s+", group, flags=re.I)
            if all(self._clause(ticket, c) for c in clauses if c.strip("() ")):
                return True
        return False

    def _clause(self, t: Ticket, clause: str) -> bool:
        clause = clause.strip().strip("() ")
        if not clause:
            return True
        # field ~ "text"
        if m := re.match(r'(\w+)\s*~\s*"?([^"]+)"?', clause):
            field, needle = m.group(1).lower(), m.group(2).lower()
            hay = {
                "text": f"{t.summary} {t.description}",
                "summary": t.summary,
                "description": t.description,
                "comment": " ".join(t.comments),
            }.get(field, "")
            return needle in hay.lower()
        # field in (a, b, c) — the ')' may already have been eaten by
        # the grouping-paren strip above, so it's optional here
        if m := re.match(r'(\w+)\s+in\s*\(([^)]+)\)?', clause, re.I):
            field = m.group(1).lower()
            vals = [v.strip().strip('"\'') for v in m.group(2).split(",")]
            return any(self._eq(t, field, v) for v in vals)
        # field = value
        if m := re.match(r'(\w+)\s*=\s*"?([^"]+?)"?\s*$', clause):
            return self._eq(t, m.group(1).lower(), m.group(2).strip())
        # unrecognized clause — don't hide the board over it
        return True

    def _eq(self, t: Ticket, field: str, val: str) -> bool:
        v = val.lower()
        if field == "project":
            return t.key.split("-")[0].lower() == v
        if field == "key":
            return t.key.lower() == v
        if field == "status":
            return t.status.value.lower() == v
        if field in ("issuetype", "type"):
            return t.type.value.lower() == v
        if field == "labels":
            return v in [l.lower() for l in t.labels]
        if field == "assignee":
            return (t.assignee or "").lower() == v
        if field == "reporter":
            return (t.reporter or "").lower() == v
        return True

    # ---------- JiraClient interface ----------

    def list_tickets(self, query: Optional[str] = None) -> list[Ticket]:
        return [
            copy.deepcopy(t)
            for t in self._tickets.values()
            if self._matches(t, query or "")
        ]

    def get_ticket(self, key: str) -> Optional[Ticket]:
        t = self._tickets.get(key)
        return copy.deepcopy(t) if t else None

    def set_story_points(self, key: str, points: float) -> Optional[Ticket]:
        t = self._tickets.get(key)
        if t:
            t.story_points = points
        return self.get_ticket(key)

    def add_comment(self, key: str, body: str) -> Optional[Ticket]:
        t = self._tickets.get(key)
        if t:
            t.comments.append(body)
        return self.get_ticket(key)

    def update_field(self, key: str, field: str, value: str) -> bool:
        """Same semantics as JiraRestClient.update_field — labels merge
        instead of replacing."""
        t = self._tickets.get(key)
        if not t:
            return False
        if field == "summary":
            t.summary = value.strip()
        elif field == "description":
            t.description = value
        elif field == "labels":
            new = {s.strip() for s in value.split(",") if s.strip()}
            t.labels = sorted(set(t.labels) | new)
        else:
            return False
        return True

    def create_issue(
        self, summary: str, description: str, issue_type: str
    ) -> Optional[Ticket]:
        """Mint the next DEMO-N key so the demo exercises the real
        create flow — the issue lands in the canned store and can be
        picked/estimated like any other ticket."""
        n = max(
            (
                int(k.split("-")[1])
                for k in self._tickets
                if k.startswith("DEMO-") and k.split("-")[1].isdigit()
            ),
            default=0,
        ) + 1
        t = Ticket(
            key=f"DEMO-{n}",
            summary=summary.strip(),
            description=description or "",
            type={
                "story": TicketType.STORY,
                "bug": TicketType.BUG,
            }.get((issue_type or "").lower(), TicketType.TASK),
        )
        self._tickets[t.key] = t
        return self.get_ticket(t.key)

    def list_statuses(self) -> list[str]:
        return sorted({t.status.value for t in self._tickets.values()})
