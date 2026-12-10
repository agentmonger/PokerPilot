---
name: scrumai
description: How to run and navigate the ScrumAI planning-poker app (FastAPI + React + Ollama/Llama) on this machine.
---

# ScrumAI — run & architecture notes

AI Scrum Master for Planning Poker. LLM (Ollama/Llama 3.1) writes the
facilitation messages; deterministic Python owns rules, phases, persistence.

## Run (3 terminals)

```powershell
# 1. Ollama (if not already running in tray)
ollama serve

# 2. Backend — reads backend/.env
cd backend
python -m uvicorn app.main:app --reload --port 8001

# 3. Frontend — reads frontend/.env
cd frontend
npm run dev          # http://localhost:5173
```

- Port 8000 is blocked on this machine (WinError 10013, reserved range) — always use 8001.
- `python`/`uvicorn` CLIs aren't on Git Bash PATH — use `python -m uvicorn`.
- Node is at `C:\Program Files\nodejs` — may need `export PATH="/c/Program Files/nodejs:$PATH"` in Git Bash.

## Ollama GPU gotcha (RTX 50-series)

`ollama ps` showing `100% CPU` = GPU discovery failed. Fix: copy DLLs from
`%LOCALAPPDATA%\Programs\Ollama\lib\ollama\cuda_v13\` into `lib\ollama\`,
restart Ollama → `100% GPU`.

## Architecture map

- `backend/app/main.py` — REST + WS routing, CORS, store/rooms wiring
- `backend/app/ws.py` — Room state machine + broadcast; the ONLY place the agent is invoked (`run_agent` at start, `analyze_votes`/`propose` at reveal, `answer_question` on chat)
- `backend/app/agent/graph.py` — LangGraph nodes + `_get_llm()`/`_chat()` (LLM optional, heuristic fallbacks)
- `backend/app/agent/prompts.py` — prompt templates (`str.format` slots)
- `backend/app/jira/` — `JiraClient` protocol; `LocalTicketStore` = JSON file impl; `jira_client.py` = stub for real Jira
- `backend/data/tickets.json` — the ticket store
- `frontend/src/components/Room.tsx` — session UI; `src/api.ts` — REST calls

## Config

- `backend/.env` — SERVER_PORT, CORS_ORIGINS, TICKETS_FILE, OLLAMA_BASE_URL, OLLAMA_MODEL, (future) JIRA_*
- `frontend/.env` — VITE_PORT, VITE_BACKEND_URL
- `.env` files are gitignored; `.env.example` files are the reference.

## Conventions / gotchas

- WS actions (client→server): join, start, vote, approve, adjust, propose, chat — all gated by `SessionPhase` server-side; only SM can approve/adjust/propose.
- `str.format` `{placeholders}` in prompts.py are filled in graph.py — keep names in sync.
- Windows: multiple uvicorn processes CAN bind the same port (SO_REUSEADDR) — check `netstat -ano | grep :8001` for orphans if behavior seems stale.
- Planning doc for AI-driven features: `docs/PLAN-ai-facilitator.md`.
