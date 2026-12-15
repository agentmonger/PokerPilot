# Copyright (C) 2026 PokerPilot contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""JiraClient protocol — the seam between the agent and any ticket backend.

Implementations:
  - JiraRestClient  (real Jira Cloud REST API)
"""
from __future__ import annotations

from typing import Optional, Protocol

from app.models import Ticket


class JiraClient(Protocol):
    """Anything the agent uses to read/write tickets must satisfy this."""

    def list_tickets(self, query: Optional[str] = None) -> list[Ticket]:
        """`query` is a JQL string; None = the store's default listing."""
        ...

    def get_ticket(self, key: str) -> Optional[Ticket]:
        ...

    def set_story_points(self, key: str, points: float) -> Optional[Ticket]:
        ...

    def add_comment(self, key: str, body: str) -> Optional[Ticket]:
        ...

    def update_field(self, key: str, field: str, value: str) -> bool:
        """Apply one SM-approved field edit (summary/description/labels)."""
        ...

    def create_issue(
        self, summary: str, description: str, issue_type: str
    ) -> Optional[Ticket]:
        """File a NEW issue — returns the created ticket (real key +
        browse url), None on failure."""
        ...

    def list_statuses(self) -> list[str]:
        """Status names valid in this project — fed to the NL→JQL
        translator so it writes real names, not guesses."""
        ...
