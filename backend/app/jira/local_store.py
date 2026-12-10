"""Local JSON-file implementation of JiraClient (Jira stand-in for v1)."""
from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Optional

from app.models import Ticket


class LocalTicketStore:
    """Reads/writes tickets from a JSON file shaped like a Jira export."""

    def __init__(self, path: str | Path):
        self._path = Path(path)
        self._lock = threading.Lock()
        if not self._path.exists():
            self._path.parent.mkdir(parents=True, exist_ok=True)
            self._path.write_text(json.dumps({"tickets": []}, indent=2))

    # ---------- persistence helpers ----------

    def _load(self) -> list[Ticket]:
        data = json.loads(self._path.read_text())
        return [Ticket(**t) for t in data.get("tickets", [])]

    def _save(self, tickets: list[Ticket]) -> None:
        payload = {"tickets": [t.model_dump(mode="json") for t in tickets]}
        self._path.write_text(json.dumps(payload, indent=2))

    def _update(self, key: str, **changes) -> Optional[Ticket]:
        with self._lock:
            tickets = self._load()
            for t in tickets:
                if t.key == key:
                    updated = t.model_copy(update=changes)
                    tickets[tickets.index(t)] = updated
                    self._save(tickets)
                    return updated
        return None

    # ---------- JiraClient interface ----------

    def list_tickets(self) -> list[Ticket]:
        return self._load()

    def get_ticket(self, key: str) -> Optional[Ticket]:
        return next((t for t in self._load() if t.key == key), None)

    def set_story_points(self, key: str, points: float) -> Optional[Ticket]:
        return self._update(key, story_points=points)

    def add_comment(self, key: str, body: str) -> Optional[Ticket]:
        ticket = self.get_ticket(key)
        if ticket is None:
            return None
        return self._update(key, comments=[*ticket.comments, body])

    def set_assignee(self, key: str, assignee: str) -> Optional[Ticket]:
        return self._update(key, assignee=assignee)
