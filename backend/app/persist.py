# Copyright (C) 2026 PokerPilot contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Room snapshots — one JSON file per session so live meetings survive
backend restarts and --reload.

Deliberately dumb storage: it writes, reads and deletes JSON under
PERSIST_DIR. Serializing a Meeting into a dict (and rebuilding one)
lives in ws.py — the store layer shouldn't know room internals.
"""
import json
import logging
import os
from typing import Optional

log = logging.getLogger(__name__)

# PERSIST_DIR="" disables snapshots outright (unit tests, throwaway dev
# boxes); unset falls back to backend/data/rooms next to the app code
_DEFAULT_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "data",
    "rooms",
)


def _dir() -> Optional[str]:
    return os.getenv("PERSIST_DIR", _DEFAULT_DIR) or None


def save(session_id: str, payload: dict) -> None:
    """Atomic write — tmp file + rename so a crash mid-save can't
    leave a torn JSON that poisons the next boot."""
    d = _dir()
    if d is None:
        return
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, f"{session_id}.json")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f)
    os.replace(tmp, path)


def read_all() -> list[tuple[str, dict]]:
    """Every snapshot on disk as (session_id, payload). A corrupt file
    warns and skips — it must never take the boot down."""
    d = _dir()
    if d is None or not os.path.isdir(d):
        return []
    out: list[tuple[str, dict]] = []
    for name in sorted(os.listdir(d)):
        if not name.endswith(".json"):
            continue
        path = os.path.join(d, name)
        try:
            with open(path, encoding="utf-8") as f:
                out.append((name[:-5], json.load(f)))
        except Exception:
            log.warning("persist: skipping corrupt snapshot %s", path)
    return out


def drop(session_id: str) -> None:
    """Remove a room's snapshot — ended or evicted sessions shouldn't
    resurrect on the next boot."""
    d = _dir()
    if d is None:
        return
    try:
        os.remove(os.path.join(d, f"{session_id}.json"))
    except FileNotFoundError:
        pass
    except OSError:
        log.warning("persist: couldn't drop snapshot for %s", session_id)
