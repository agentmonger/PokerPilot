"""One-off: backfill the PP (PokerPilot) Jira project with tickets for
work already shipped, then close them in a completed sprint.

Usage (backend/.env must hold JIRA_DOMAIN/EMAIL/API_TOKEN):
    python scripts/jira_backfill.py
"""
import os
import sys

import requests
from dotenv import load_dotenv

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))
load_dotenv(os.path.join(os.path.dirname(__file__), "..", "backend", ".env"))

DOMAIN = os.environ["JIRA_DOMAIN"].strip().removeprefix("https://").removesuffix("/")
BASE = f"https://{DOMAIN}"
AUTH = (os.environ["JIRA_EMAIL"], os.environ["JIRA_API_TOKEN"])
PROJECT = "PP"

# (type, summary, description)
ISSUES = [
    ("Story", "Planning poker app — FastAPI + React + Llama facilitator",
     "Initial working app: FastAPI backend, React UI, Ollama/Llama agent. (b4bed80, ee355a3)"),
    ("Story", "LLM-facilitated estimation — reasoned proposals + discussion loop",
     "Let the LLM facilitate rounds instead of scripted flow. (12a1f4e)"),
    ("Story", "ReAct agent loop — LLM calls tools",
     "agent_step ReAct loop; LLM a hard dependency. (1a1dde2)"),
    ("Story", "Shareable session rooms + deeper agent control",
     "Rooms reachable via invite link; agent drives session events. (314ba3b)"),
    ("Story", "Whisper — private facilitator replies",
     "Agent chooses private vs public reply per message. (ac905f1)"),
    ("Story", "Agent voice I/O",
     "faster-whisper transcription + voice replies. (ef84f06)"),
    ("Story", "Real Jira Cloud backend — drop local JSON store",
     "JiraRestClient against real Jira Cloud REST. (e029a6d)"),
    ("Story", "Invite links + search-gated ticket listing",
     "Shareable session links; tickets only appear after a search. (38c839a, c57f6bc)"),
    ("Story", "Agent context hygiene — chat debounce + history compaction",
     "Batch rapid chat into one turn; bound prompt growth. (2979ae9, fb7ff67)"),
    ("Story", "Meetings containing per-ticket estimation rounds",
     "Session restructured: meeting > rounds, per-round facilitator memory. (5d7d5c5)"),
    ("Story", "Lobby facilitator memory + live session snapshot grounding",
     "Pre-round questions answered by grounded lobby agent. (81478cc, daa859c)"),
    ("Story", "NL→JQL 'Ask AI' with canonical status names + self-correction",
     "English queries translated to JQL; quoted statuses; one retry on reject. (b4eb9e0, 4a6e751)"),
    ("Story", "Non-blocking event loop + dropped-socket resilience",
     "Blocking Jira/LLM calls via asyncio.to_thread; rooms survive drops. (23ededd)"),
    ("Story", "SM ticket hopping + page-refresh survival",
     "Switch between open rounds; uid-based rejoin after refresh. (129edc3)"),
    ("Story", "Per-person private facilitator memory + read-only ticket peek",
     "Whisper-bound private memory per participant; ticket peek modal. (db260c3)"),
    ("Story", "Deterministic vote reveal + search-grown bucket",
     "Reveal fires deterministically; bucket grows per search, SM-pruneable. (2b7a957)"),
    ("Story", "Scrum Master role lifecycle — ownership, delegation, claim",
     "Creator owns SM; delegate/accept hands over; leaderless claim. (96de3f3)"),
    ("Story", "SM-gated joins, name-collision numbering, kick",
     "Pending queue; dev2 auto-suffix; kick removes with 4403. (85a8f31)"),
    ("Story", "Dead-session recovery + pre-estimated ticket accounting",
     "4405 screen leads home; pre-set SP counted separately. (bb361fd, 50efac6)"),
    ("Story", "SM-gated ticket edits — batch review + commit preview",
     "Discuss-first refining; extracted field edits reviewed in one modal then written to Jira. (2800855, 447e1a9, f7f6df1)"),
    ("Story", "Full Jira surface in ticket peek — links + extras map",
     "Issue links + every other Jira field labeled in peek. (9f09b99, 39de036)"),
    ("Story", "ScrumAI → PokerPilot rename + AGPL-3.0 license",
     "Full codebase rename; AGPL license added. (735a0b9, 7b6d60e)"),
    ("Story", "DEMO_MODE + one-command docker-compose stack",
     "Canned tickets for demos; compose brings up the whole app. (7571252)"),
    ("Story", "CI workflow + coverage tooling on both stacks",
     "GitHub Actions CI; pytest-cov + coverage-v8. (d5fdfeb, 7bafb65)"),
    ("Story", "Session security hardening + bounded inputs + edge suites",
     "Input bounds, ws dedup, +177 edge tests, Room split. (aec6884, a8f0b39, e65b2b8)"),
    ("Story", "Session wrap-up — end_session, LLM farewell, celebration screen",
     "SM ends session; roster broadcast; LLM farewell w/ SM note; seasonal FX, floating names, superlatives, join/knock toasts. (15a8408, 404ad02, 60c7d7d)"),
    ("Story", "Demo recorder — Playwright + captions + amber pulses + auto-trim",
     "4-persona recorded demo; dead() spans → cuts.json → ffmpeg trim; attention pulses. (2cae7aa, 601eb23)"),
    ("Story", "Open-in-Jira link on tickets",
     "Ticket.url from the client; peek modal shows 'Open in Jira ↗'. (uncommitted)"),
    ("Bug", "Agent leaked chat numbers as votes",
     "Chat lines starting with numbers were counted as votes. Fixed. (3448b9e)"),
    ("Bug", "Whispers leaked into public chat / later turns",
     "Private replies surfaced in shared memory. Fixed. (d3afce3, ef84f06)"),
    ("Bug", "Reveal guard + leaked tool-call text in output",
     "Tool-call JSON leaked into replies; reveal could fire early. Fixed. (2252640)"),
    ("Bug", "Crash when parallel tool calls write the same state channel",
     "Concurrent tool writes raced the state channel. Fixed. (409c30b)"),
    ("Bug", "Jira field-write failures hidden",
     "Write errors were swallowed — now logged. Fixed. (06e7d63)"),
    ("Bug", "Field-edit extraction missed suggested changes",
     "Extractor dropped edits + schema drift crashed parsing. Fixed. (447e1a9, a02ca0f)"),
    ("Bug", "Committed-but-not-closed rounds missing from wrap-up stats",
     "Ending right after a commit dropped it from the recap. Fixed. (701dd88)"),
]

SPRINT_NAME = "Sprint 0 — Foundation"


def adf(text):
    return {
        "type": "doc", "version": 1,
        "content": [{
            "type": "paragraph",
            "content": [{"type": "text", "text": text}],
        }],
    }


def main():
    # console is cp1252 — never let a non-ASCII char kill a print
    sys.stdout.reconfigure(errors="replace")

    # existing issues → skip re-creation on rerun
    existing = {
        i["key"]
        for i in requests.get(
            f"{BASE}/rest/api/3/search/jql",
            auth=AUTH, timeout=20,
            params={"jql": f'project = {PROJECT}', "maxResults": 200,
                    "fields": "summary"},
        ).json().get("issues", [])
    }
    existing_summaries = set()
    if existing:
        for i in requests.get(
            f"{BASE}/rest/api/3/search/jql",
            auth=AUTH, timeout=20,
            params={"jql": f'project = {PROJECT}', "maxResults": 200,
                    "fields": "summary"},
        ).json()["issues"]:
            existing_summaries.add(i["fields"]["summary"])

    created = []
    for itype, summary, desc in ISSUES:
        if summary in existing_summaries:
            print("skip (exists):", summary)
            continue
        r = requests.post(
            f"{BASE}/rest/api/3/issue", auth=AUTH, timeout=20,
            json={"fields": {
                "project": {"key": PROJECT},
                "summary": summary,
                "description": adf(desc),
                "issuetype": {"name": itype},
            }},
        )
        if r.status_code != 201:
            print("FAILED", summary, r.status_code, r.text[:300])
            continue
        key = r.json()["key"]
        created.append(key)
        # console is cp1252 — keep the log line ASCII
        safe = summary[:60].encode("ascii", "replace").decode()
        print("created", key, itype, "-", safe)

    keys = created or sorted(existing)
    print(f"\n{len(keys)} issues in play")

    # board → sprint
    boards = requests.get(
        f"{BASE}/rest/agile/1.0/board", auth=AUTH, timeout=20,
        params={"projectKeyOrId": PROJECT},
    ).json().get("values", [])
    if not boards:
        print("no agile board for", PROJECT, "— skipping sprint")
    else:
        board_id = boards[0]["id"]
        sprint = requests.post(
            f"{BASE}/rest/agile/1.0/sprint", auth=AUTH, timeout=20,
            json={"name": SPRINT_NAME, "originBoardId": board_id},
        )
        if sprint.status_code not in (200, 201):
            print("sprint create failed:", sprint.status_code, sprint.text[:300])
            sprint_id = None
        else:
            sprint_id = sprint.json()["id"]
            requests.post(
                f"{BASE}/rest/agile/1.0/sprint/{sprint_id}/issue",
                auth=AUTH, timeout=20, json={"issues": keys})
            # state PUTs need name + dates — bare {state} gets a 400
            body = {
                "name": SPRINT_NAME,
                "startDate": "2026-12-01T09:00:00.000+00:00",
                "endDate": "2026-12-14T17:00:00.000+00:00",
            }
            r = requests.put(
                f"{BASE}/rest/agile/1.0/sprint/{sprint_id}",
                auth=AUTH, timeout=20,
                json={**body, "state": "active"})
            print("sprint", sprint_id, "active:", r.status_code)

    # transition every issue to Done
    done = 0
    for key in keys:
        trans = requests.get(
            f"{BASE}/rest/api/3/issue/{key}/transitions",
            auth=AUTH, timeout=15).json().get("transitions", [])
        tid = next(
            (t["id"] for t in trans if t["name"].lower() == "done"), None)
        if tid and requests.post(
            f"{BASE}/rest/api/3/issue/{key}/transitions",
            auth=AUTH, timeout=15, json={"transition": {"id": tid}},
        ).status_code == 204:
            done += 1
        else:
            print("no Done transition for", key,
                  [t["name"] for t in trans])
    print(f"{done}/{len(keys)} marked Done")

    if sprint_id:
        r = requests.put(
            f"{BASE}/rest/agile/1.0/sprint/{sprint_id}",
            auth=AUTH, timeout=20,
            json={**body, "state": "closed"})
        print("sprint closed:", r.status_code)


if __name__ == "__main__":
    main()
