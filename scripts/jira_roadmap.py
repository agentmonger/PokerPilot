"""Create PokerPilot roadmap tickets in the PP Jira project (open, To Do).

    python scripts/jira_roadmap.py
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
H = {"Accept": "application/json", "Content-Type": "application/json"}
PROJECT = "PP"

ISSUES = [
    ("Story", "Rate limiting — session creation, chat, joins, voice",
     "Public-instance abuse protection. No rate limit today: one client can spam "
     "POST /api/sessions, flood chat turns (each hits Ollama), or hammer the voice "
     "endpoint. Add per-IP token bucket on session create + chat + join + voice. "
     "Launch-blocker if hosted publicly."),
    ("Story", "Agent create-issue tool — new Jira tickets mid-session",
     "Teams discover missing work during refinement ('we need a spike for rate "
     "limiting'). Agent can edit existing tickets but cannot create. Add a "
     "create_issue tool so Pilot files a real Jira issue on request — core to the "
     "AI-scrum-master story."),
    ("Story", "Session persistence — rooms survive backend restarts",
     "Sessions are in-memory only (ws.py RoomManager). A restart or --reload "
     "kills every live room. Persist room state (SQLite or JSON snapshots) so "
     "sessions resume after deploys/restarts."),
    ("Task", "Naming decision: human 'Scrum Master' vs Pilot 'AI Scrum Master'",
     "Home page calls Pilot 'the AI Scrum Master' while the human creator is also "
     "'Scrum Master' in-room — terminology collision. Decide once: Pilot -> "
     "'facilitator'/'host', or human role -> 'host'. Lock before launch copy ships."),
    ("Story", "Revote / re-estimate a round",
     "Real teams re-vote when the spread doesn't converge (5 vs 8). Rounds are "
     "one-shot today. Add 'Revote' so the SM can reopen the deck on the same "
     "ticket after discussion."),
    ("Story", "Export session summary — copy wrap-up as markdown",
     "Button on the wrap-up screen to copy the recap (tickets estimated, SP "
     "totals, highlights) as markdown for pasting into sprint notes / Slack."),
    ("Story", "Post session wrap-up back to Jira",
     "Close the Jira-native loop: post the session recap as a comment on the "
     "estimated tickets (or a sprint note) so Jira holds the audit trail."),
    ("Story", "Keyboard shortcuts — number keys vote, R reveals",
     "While voting is open, pressing a card's number selects it; R triggers "
     "reveal for the SM. Power-user expectation for planning tools."),
    ("Story", "Round timer / timebox option",
     "Optional per-round countdown (e.g. 2 min discuss then auto-reveal nudge). "
     "Classic planning-poker feature; keeps sessions moving."),
    ("Story", "Mobile layout pass — voters joining from phones",
     "Voters often join via phone link. Audit the room grid, cards, and peek "
     "modal on small screens; ensure tap targets and layout hold up."),
    ("Story", "QR code on the invite link",
     "Share-in-a-physical-room affordance: QR next to the invite link on the "
     "home/lobby screen. Cheap charm, reads well in demos."),
]

existing = {i["fields"]["summary"] for i in requests.get(
    f"{BASE}/rest/api/3/search/jql",
    params={"jql": f"project = {PROJECT}", "fields": "summary", "maxResults": 200},
    headers=H, auth=AUTH).json()["issues"]}

made = []
for typ, summary, desc in ISSUES:
    if summary in existing:
        print(f"skip (exists): {summary}")
        continue
    r = requests.post(f"{BASE}/rest/api/3/issue", headers=H, auth=AUTH, json={
        "fields": {"project": {"key": PROJECT}, "summary": summary,
                   "issuetype": {"name": typ},
                   "description": {"type": "doc", "version": 1, "content": [
                       {"type": "paragraph", "content": [
                           {"type": "text", "text": desc}]}]}}})
    if r.status_code != 201:
        print(f"FAIL {r.status_code} {summary}: {r.text[:200]}")
        continue
    key = r.json()["key"]
    made.append(key)
    print(f"{key}: {summary}")

print(f"\nCreated {len(made)} tickets")
