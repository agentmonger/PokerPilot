# PokerPilot

**An AI facilitator that runs your planning poker — on the LLM you
choose: fully local (Ollama), your OpenAI-compatible gateway, or
Claude.**

[![License: AGPL v3](https://img.shields.io/badge/License-AGPL_v3-blue.svg)](LICENSE)
[![CI](https://github.com/agentmonger/PokerPilot/actions/workflows/ci.yml/badge.svg)](https://github.com/agentmonger/PokerPilot/actions/workflows/ci.yml)
[![Site](https://img.shields.io/badge/site-pokerpilot.agentmonger.com-green)](https://pokerpilot.agentmonger.com)

The LLM doesn't just tally votes — it *facilitates*: presents tickets,
moderates the discussion, answers questions, captures requested ticket
edits for review, weighs the vote spread, and proposes a consensus
estimate. A human Scrum Master keeps final say; approved estimates and
field edits are written back to Jira.

![PokerPilot demo — search backlog, discuss, review edits, vote, agent proposes, commit](.github/demo.gif)

*Demo mode — the agent facilitates the whole round, from backlog
search to an approved estimate written back to Jira.*

## Why

- **Your LLM, your call** — run fully local on Ollama (nothing leaves
  your machine), or point it at an OpenAI-compatible endpoint or Claude;
  either way the model is one configurable seam
- **A facilitator, not a scorecard** — a ReAct agent with tools drives
  the session instead of a fixed script
- **Refine while you estimate** — discussion happens *before* cards are
  revealed (no anchoring), and ticket edits requested in chat get
  captured, reviewed in one batch, and written back to Jira
- **One command to try it** — `docker compose up` starts demo mode with
  a canned backlog; no Jira credentials needed (just an LLM endpoint —
  see the recipe below)

## Features

- Real-time multiplayer sessions over WebSocket — invite link, SM-gated
  joins, role delegation, kick
- Discussion-first rounds: cards stay hidden during refining, then a
  Fibonacci vote
- Field-edit extraction: "change the title to…" in chat → batched review
  modal → one submit writes everything to Jira
- Natural-language backlog search ("ask AI") or raw JQL — both work
- Private 1:1 channel with the facilitator (`/pm …` or the private tick)
- Voice input via faster-whisper (optional)
- `DEMO_MODE` canned store + app-only docker compose stack for
  zero-setup trials and safe demo recordings

## Architecture

```mermaid
flowchart LR
    UI["React + Vite + Tailwind<br/>(browser)"]
    API["FastAPI<br/>REST + WebSocket"]
    AGENT["ReAct agent loop<br/>LangGraph + tools.py"]
    LLM["Your LLM<br/>Ollama · OpenAI-compatible · Claude"]
    STORE{"JiraClient<br/>protocol"}
    JIRA[("Jira Cloud")]
    DEMO[("DemoStore<br/>canned DEMO-* tickets")]
    WHISPER["faster-whisper<br/>(voice input)"]

    UI <-->|"JSON over REST + ws"| API
    API --> AGENT
    AGENT <-->|"tool calls"| LLM
    API --> STORE
    STORE --> JIRA
    STORE -.->|"DEMO_MODE=1"| DEMO
    UI -->|"audio clip"| API --> WHISPER
```

Python owns transport, validation, and the phase machine — the model
only *proposes*; deterministic code decides what actually happens.

## Prerequisites

1. **An LLM endpoint** — the agent is the facilitator; without one the
   session cannot run. The stack installs none — it connects to whatever
   you give it. Pick one path:

   **a) Have an LLM API already?** Point the app at it:

   - **Ollama anywhere** — `LLM_OLLAMA_BASE_URL` (or `LLM_BASE_URL`) =
     its address (org-shared server, another box)
   - **OpenAI-compatible** — `LLM_PROVIDER=openai` + `LLM_BASE_URL` +
     `LLM_API_KEY` (OpenAI, Azure, vLLM, LiteLLM…)
   - **Claude** — `LLM_PROVIDER=anthropic` + `LLM_API_KEY`

   **b) No LLM ready? Ollama local is two quick commands:**

   ```powershell
   # install — any ONE of:
   winget install Ollama.Ollama                                   # Windows
   curl -fsSL https://ollama.com/install.sh | sh                  # Linux / macOS
   docker run -d -p 11434:11434 -v ollama:/root/.ollama ollama/ollama  # any Docker host

   # pull the model once (~5 GB — the app itself never downloads one)
   ollama pull llama3.1:8b
   ```

   Done — that's the whole setup. `docker compose up` finds a
   host Ollama automatically (`host.docker.internal:11434`), so you
   never touch `.env`. Ollama on a *different* machine works too —
   set `LLM_OLLAMA_BASE_URL=http://<host>:11434`.
   >
   > **GPU note (RTX 50-series, Ollama path):** Ollama's GPU discovery
   > can fail on Blackwell cards. If `ollama ps` shows `100% CPU`, copy
   > the DLLs from `%LOCALAPPDATA%\Programs\Ollama\lib\ollama\cuda_v13\`
   > into `%LOCALAPPDATA%\Programs\Ollama\lib\ollama\` and restart
   > Ollama.

2. **Python 3.11+** and **Node 18+** (local dev only — Docker needs neither)

## Run

### Docker — one command, no Jira needed

```powershell
docker compose up -d --build
```

Then open http://localhost:8080. App-only stack — it installs **no**
LLM; it just connects to the endpoint from step 1 (host Ollama is
found automatically, `.env` edits only needed for remote/hosted
providers). Starts
in **DEMO_MODE**: a canned
backlog (project `DEMO`) with all writes kept in memory, so you can try
the whole flow — sessions, estimating, Jira writes — with zero
credentials. To run against real Jira instead:

```powershell
DEMO_MODE=0 JIRA_DOMAIN=you.atlassian.net JIRA_EMAIL=you@co.com `
  JIRA_API_TOKEN=… JIRA_JQL="project = SCRUM" docker compose up
```

CPU works but the default 8B model is slow — a GPU on the Ollama host
helps a lot (see the RTX-50 note above).

### Exposing it to the network

The compose stack already puts nginx in front of uvicorn —
`frontend/nginx.conf` is the edge, and it ships with flood limits
tuned to never hit humans:

- **50 concurrent connections/IP** — a session holds one long-lived
  WebSocket; covers ~15-20 people behind a shared office NAT
- **2 req/s per IP** on `/api/`, `/ws/`, and static files (burst
  absorbs page loads)
- **1 req/s per IP** on the expensive POSTs — `POST /api/sessions`
  (spawns a facilitator) and `POST /api/transcribe` (CPU audio decode)
- **Slowloris** — request headers must land in 15s
- Trips return **429**, same as the in-app buckets (`backend/app/ratelimit.py`)
- **Global ceilings** in the app itself bound the *distributed* case —
  per-IP buckets can't stop a botnet with N IPs, so `MAX_ROOMS` (200)
  and `MAX_TOTAL_SOCKETS` (1000) cap total size regardless of source

Two things to know for a real deploy:

- `docker-compose.yml` sets `FORWARDED_ALLOW_IPS=*` on the backend so
  the in-app per-IP buckets see real client IPs through the proxy. That
  is only safe because the backend's port is **not published** — if you
  expose `8001` directly, narrow it to your proxy's IP/subnet first.
- There is no TLS — put the compose stack behind your HTTPS terminator
  (or extend `nginx.conf` with a `listen 443 ssl` block) before going
  public.

### Local dev (3 terminals)

Needs the prerequisites above, plus Jira credentials (or
`DEMO_MODE=1` in `backend/.env`).

```powershell
# 1. LLM — for the default Ollama provider, it's usually already
#    running in the tray after install.
#    Check with: curl http://localhost:11434
#    If it isn't running, start it:
ollama serve
#    (or set LLM_PROVIDER/LLM_BASE_URL/LLM_API_KEY for a hosted one —
#    no local server needed)

# 2. Backend (from backend/) — reads backend/.env
cd backend
pip install -r requirements.txt langchain-ollama   # first time only — or langchain-openai / langchain-anthropic to match your provider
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
  `OLLAMA_MODEL`, `DEMO_MODE`, `JIRA_DOMAIN`, `JIRA_EMAIL`,
  `JIRA_API_TOKEN`, `JIRA_JQL`
  (see `backend/.env.example` — Jira is required unless `DEMO_MODE=1`)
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

## Roadmap

- **v0.1** — local-first planning poker with an LLM facilitator (this)
- **Next** — more ticket stores (Azure DevOps, Linear), estimation
  presets, retrospective summaries
- **Later** — hosted version, Atlassian Marketplace app

Want a feature? Open a [Discussion](https://github.com/agentmonger/PokerPilot/discussions).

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
