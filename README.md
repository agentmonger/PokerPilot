# PokerPilot

AI Scrum Master agent — v1: real-time **Planning Poker** where a local Llama model
facilitates the session, proposes a consensus estimate, and (on Scrum Master
approval) writes story points back to the ticket store.

## Stack

- **Agent**: LangGraph + LangChain-Ollama (Llama 3.1 8B)
- **Backend**: FastAPI + WebSockets
- **Frontend**: React + Vite + Tailwind CSS
- **Ticket store**: real Jira Cloud REST (`JiraRestClient`) behind a
  `JiraClient` protocol — estimates are written back to Jira issues

## Prerequisites

1. **Ollama** — install, then pull the model:
   ```powershell
   winget install Ollama.Ollama
   ollama pull llama3.1:8b
   ```
   > **Ollama is required** — the agent is the facilitator; without it the
   > session cannot run.
   >
   > **GPU note (RTX 50-series):** Ollama's GPU discovery can fail on
   > Blackwell cards. If `ollama ps` shows `100% CPU`, copy the DLLs from
   > `%LOCALAPPDATA%\Programs\Ollama\lib\ollama\cuda_v13\` into
   > `%LOCALAPPDATA%\Programs\Ollama\lib\ollama\` and restart Ollama.

2. **Python 3.11+** and **Node 18+**

## Run

### Docker — one command, no Jira needed

```powershell
docker compose up
```

Then open http://localhost:8080. The stack pulls the Ollama model on
first run (~5 GB — grab a coffee) and starts in **DEMO_MODE**: a canned
backlog (project `DEMO`) with all writes kept in memory, so you can try
the whole flow — sessions, estimating, Jira writes — with zero
credentials. To run against real Jira instead:

```powershell
DEMO_MODE=0 JIRA_DOMAIN=you.atlassian.net JIRA_EMAIL=you@co.com `
  JIRA_API_TOKEN=… JIRA_JQL="project = SCRUM" docker compose up
```

CPU works but the default 8B model is slow — a GPU helps a lot
(uncomment the `deploy` block in `docker-compose.yml` on NVIDIA).

### Local dev (3 terminals)

Prereqs: Python 3.11+, Node 18+, Ollama running, Jira credentials (or
`DEMO_MODE=1` in `backend/.env`).

```powershell
# 1. Ollama — usually already running in the tray after install.
#    Check with: curl http://localhost:11434
#    If it isn't running, start it:
ollama serve

# 2. Backend (from backend/) — reads backend/.env
cd backend
pip install -r requirements.txt     # first time only
copy .env.example .env              # first time only, then edit
python -m uvicorn app.main:app --reload --port 8001

# 3. Frontend (new terminal, from frontend/) — reads frontend/.env
cd frontend
npm install                         # first time only
npm run dev
```

Open http://localhost:5173 — **Create session** (you're its Scrum
Master), search the Jira backlog inside the room, and share the invite
link (visible in the header). Teammates open the link or paste the
session ID — each join waits for the SM's **Accept/Decline**; a taken
name auto-suffixes (`dev2`) and the SM can kick stale entries with ✕.
The SM can also hand the role over (→SM on a participant, they accept).
Everyone sees the same tickets — anyone can click one to read its full
details. Pick a ticket to open its estimation round; hop between tickets
freely (open rounds pause and resume), close or reopen rounds, and the
session keeps a running summary of everything covered. Chat publicly, or
tick **private** (or `/pm …`) for a 1:1 channel with the facilitator
that nobody else sees. Field-fix requests made in chat ("change the
title to …", "the description should also say …") are captured
automatically — the SM reviews them once in a batch modal before they
post to Jira, never one popup per request.

## Configuration

All knobs live in `.env` files — no code edits needed:

- **`backend/.env`** — `SERVER_PORT`, `CORS_ORIGINS`, `OLLAMA_BASE_URL`,
  `OLLAMA_MODEL`, `JIRA_DOMAIN`, `JIRA_EMAIL`, `JIRA_API_TOKEN`, `JIRA_JQL`
  (see `backend/.env.example` — Jira is required, it is the ticket store)
- **`frontend/.env`** — `VITE_PORT`, `VITE_BACKEND_URL`
  (see `frontend/.env.example`)

## Flow

`session → pick ticket → round: refining → voting → revealed → proposed → committed → close → next ticket`

1. SM creates a session and searches Jira inside it (preset / JQL /
   natural language via Ask AI) — results broadcast to everyone
2. SM picks a ticket (**Discuss**) — the round opens in *refining*: the
   agent presents it and the team talks, cards stay hidden so nobody
   anchors. After ~45s of quiet (env-tunable `IDLE_REVIEW_SEC`) the SM's
   review button pulses "Ready for review"
3. **Review changes** — one LLM pass over the whole discussion extracts
   every requested field edit (summary/description/labels); the SM
   edits or drops each row in one modal, and **Submit changes** runs a
   single polish pass then writes them all to Jira
4. **Start estimating →** — cards appear and the team votes Fibonacci
   over WebSocket
5. Agent reveals votes, weighs spread + discussion, proposes via tools
6. SM approves (or adjusts) → `story_points` + a comment are written to
   the Jira issue via `JiraRestClient`; SM closes the round and picks
   the next ticket

## Licensing

Copyright (C) 2026 PokerPilot contributors.

PokerPilot is free and open source under the **GNU Affero General Public
License v3.0** (AGPL-3.0) — see [`LICENSE`](LICENSE).

**Commercial licenses** are available for companies that want to embed,
re-brand, or host PokerPilot without AGPL obligations. For commercial
licensing inquiries, open a GitHub Discussion or contact the maintainer
via the GitHub profile.

## Attribution

Built with [Llama](https://www.llama.com/) (Llama 3.1 via Ollama),
subject to the Llama Community License.
