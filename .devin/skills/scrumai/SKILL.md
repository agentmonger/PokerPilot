---
name: scrumai
description: How to run and navigate the ScrumAI planning-poker app (FastAPI + React + Ollama/Llama) on this machine.
---

# ScrumAI — run & architecture notes

AI Scrum Master for Planning Poker. LLM (Ollama/Llama 3.1) writes the
facilitation via a ReAct agent loop (LLM calls tools); Ollama is REQUIRED —
no fallbacks, the app stops without it. Python owns tools, guards, transport.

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
- `backend/app/ws.py` — `Meeting` (the session: connections, participants, shared ticket pool, join/search/pick/close/chat routing) + `Round` (per-ticket estimation sub-session: phase machine + its OWN agent memory). `Round._agent_turn` is the ONLY caller of the agent; owns vote guards, whisper delivery, chat debounce, history compaction, whisper scrubbing
- `backend/app/agent/graph.py` — ReAct loop (agent ⇄ ToolNode); `agent_step` is the only entry point, raises if Ollama is down; `_repair_tool_calls` converts leaked text tool-calls into real ones
- `backend/app/agent/tools.py` — the agent's 10 tools: get_ticket/get_participants/get_votes/get_discussion (reads), reveal/add_note/start_discussion/propose/commit_estimate/whisper (writes, validated)
- `backend/app/agent/prompts.py` — SYSTEM_PROMPT constant (role rules, chat-vs-vote, whisper etiquette)
- `backend/app/voice.py` — self-contained faster-whisper transcriber + `/api/transcribe` router (ctranslate2 pinned 4.5.0 — 4.9+ segfaults on this CPU)
- `backend/app/jira/` — `JiraClient` protocol; `jira_client.py` = real Jira Cloud REST (only store); `nl_query.py` = NL→JQL one-shot translator
- `frontend/src/components/Room.tsx` — session UI; `src/api.ts` — REST calls

## Config

- `backend/.env` — SERVER_PORT, CORS_ORIGINS, OLLAMA_BASE_URL, OLLAMA_MODEL, JIRA_DOMAIN/JIRA_EMAIL/JIRA_API_TOKEN/JIRA_JQL (required — Jira is the only store)
- `frontend/.env` — VITE_PORT, VITE_BACKEND_URL
- `.env` files are gitignored; `.env.example` files are the reference.

## Conventions / gotchas

- **NEVER commit without explicit user approval** — always ask first.
- WS actions (client→server): join, search, pick, close (SM-only) + vote, approve, adjust, propose, chat (round actions, gated by the round's `SessionPhase`). Chat with no open round lands in the session log (no LLM).
- Env tuning knobs (lazy-read): AGENT_HISTORY_TURNS (default 8), CHAT_DEBOUNCE_SEC (default 2.0), WHISPER_MODEL, WHISPER_DEVICE.
- Windows: multiple uvicorn processes CAN bind the same port (SO_REUSEADDR) — check `netstat -ano | grep :8001` for orphans if behavior seems stale.
- Planning doc for AI-driven features: `docs/PLAN-ai-facilitator.md`.
