---
name: pokerpilot
description: How to run and navigate the PokerPilot planning-poker app (FastAPI + React + Ollama/Llama) on this machine.
---

# PokerPilot — run & architecture notes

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

## Tests (regression suite — run before every commit)

```bash
cd backend && python -m pytest tests/ -q   # 48 ws-protocol tests, no Ollama/Jira needed
cd frontend && npm test                  # vitest — pure helpers (jql.ts)
cd frontend && npx tsc --noEmit          # typecheck
```

Backend tests fake the WebSocket/Jira store and stub `agent_step`, so they
cover the full join/role/bucket/round protocol offline. Add a scenario to
`backend/tests/` whenever a ws behavior changes.

## Ollama GPU gotcha (RTX 50-series)

`ollama ps` showing `100% CPU` = GPU discovery failed. Fix: copy DLLs from
`%LOCALAPPDATA%\Programs\Ollama\lib\ollama\cuda_v13\` into `lib\ollama\`,
restart Ollama → `100% GPU`.

## Architecture map

- `backend/app/main.py` — REST + WS routing, CORS, store/rooms wiring
- `backend/app/ws.py` — `Meeting` (the session: connections, participants, shared ticket pool, join/search/pick/close/chat routing) + `Round` (per-ticket estimation sub-session: phase machine). `_AgentMemory` = one scope of facilitator memory (history, compaction, whisper scrubbing); three scopes exist: lobby (`Meeting._mem`, answers pre-round questions), per-round (`Round._mem`), and per-person private (`Meeting._private[name]` — whisper bound to the owner's socket, structurally private)
- `backend/app/agent/graph.py` — ReAct loop (agent ⇄ ToolNode); `agent_step` is the only entry point, raises if Ollama is down; `_repair_tool_calls` converts leaked text tool-calls AND narrated proposals into real ones
- `backend/app/agent/tools.py` — the agent's 10 tools: get_ticket/get_participants/get_votes/get_discussion (reads), reveal/add_note/start_discussion/propose/commit_estimate/whisper (writes, validated)
- `backend/app/agent/graph.py` — ReAct loop + `extract_ticket_changes` + `polish_field_updates`: field edits are NOT a tool. Each round collects raw chat (`Round._chat_log`); at review moments (`review` action / propose / approve / adjust) a one-shot LLM pass (`_extract_changes`, cursor-guarded — only re-runs when chat grew) reads the whole discussion and returns `{field: {value, reason}}` — merged per field. The parser tolerates model schema drift (`{field: "text"}` bare strings work too); an unparseable answer or LLM-down returns None which leaves the cursor unmoved — Review stays retryable — and prints the raw output to the backend console for diagnosis. `_queue_changes` keeps one pending card per ticket+field and never resurrects `_settled_changes` (applied/rejected/dropped). The SM's batch submit sends `submit_changes` (msg.values = {id: edited text}, msg.dropped = [id]) → ONE `polish_field_updates` LLM pass cleans all values (grammar/structure only, facts preserved; falls back to raw text on parse failure) → `store.update_field` per field → `changes_applied` result broadcast. Legacy per-card approve_change (msg.text = SM-edited value) / reject_change still exist. approve/adjust can carry msg.text = the SM's finalized commit comment, posted verbatim. Field aliases (title→summary, tag→labels) normalize in the parser `_parse_extracted_changes`.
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
- WS actions (client→server): join, search, pick, close, remove, clear, delegate, approve_join, deny_join, kick, approve_change, reject_change, submit_changes (SM-only) + vote, approve, adjust, propose, estimate, review, chat, accept_delegate, decline_delegate, claim_sm (round actions gated by the round's `SessionPhase`). **Round flow: `pick` opens REFINING** — discussion happens with cards HIDDEN (no anchoring); chat stamps `round.last_chat_at` and after `IDLE_REVIEW_SEC` (env, default 45) of quiet the SM's Review button pulses "Ready for review" (advisory, needs ≥1 message). `review` → extraction → batch modal (edit any value, ✕ drops a row, one Submit → `submit_changes` → polish pass → Jira writes → `changes_applied` result). `estimate` → REFINING→VOTING — cards appear. `proposed_changes[]` in state carries extracted ticket edits (TicketChange: id, ticket_key, field, value, reason) — same review-queue pattern as pending joins. `pick` switches freely between open rounds (paused ones resume); closed-uncommitted rounds reopen on pick; committed is terminal. `chat` with `pm: true` or a `/pm ` prefix = private ask → per-person memory → whispered back, requires a joined name. Public chat with no open round is answered by the lobby agent. All blocking Jira/LLM calls run via `asyncio.to_thread` — never call them inline on the loop.
- **Joins are SM-gated**: only the first joiner (the creator, is_scrum_master flag honored when the roster has no SM) or a leaderless session admits directly — everyone else queues in `state.pending` until approve_join/deny_join. `Participant.uid` (Field(exclude=True) — never broadcast) is a per-tab token: same-uid rejoins reattach without re-approval (`_known_uids` remembers admitted identities across disconnects); a taken name under a different uid auto-suffixes (dev2). `kick` removes a participant and closes their sockets with 4403 → their UI shows "removed". delegate→accept_delegate hands over the SM role (single-SM invariant); claim_sm covers a leaderless session.
- Frontend: invite URL is a copyable field in the header; landing page takes a session ID OR pasted link; click a ticket row for a read-only peek (details+comments+linked issues+every other Jira field — `issuelinks`/`extra` are fetched via `fields=*all` and labeled from `/field` metadata, so per-project customs like Acceptance Criteria surface without schema changes); identity persists in `sessionStorage` per session **after admission** (refresh rejoins via uid; per-tab, cleared on Leave/4404/4403); ws reconnects with backoff and replays join. Header/stats/search bar AND the chat column are sticky; Enter in the search box routes English to Ask AI and JQL to a literal run (the executed query shows as a `ran:` caption, never rewritten into the input); `remove` on an open round closes it unestimated first (two-tap confirm in the UI).
- Env tuning knobs (lazy-read): AGENT_HISTORY_TURNS (default 8), CHAT_DEBOUNCE_SEC (default 2.0), WHISPER_MODEL, WHISPER_DEVICE.
- Windows: multiple uvicorn processes CAN bind the same port (SO_REUSEADDR) — check `netstat -ano | grep :8001` for orphans if behavior seems stale.
- Planning doc for AI-driven features: `docs/PLAN-ai-facilitator.md`.

## Git discipline

Do NOT commit unless the user explicitly says to. Implement + verify
(tests, tsc), report, and stop — the user reviews before every commit.
