# ScrumAI

AI Scrum Master agent — v1: real-time **Planning Poker** where a local Llama model
facilitates the session, proposes a consensus estimate, and (on Scrum Master
approval) writes story points back to the ticket store.

## Stack

- **Agent**: LangGraph + LangChain-Ollama (Llama 3.1 8B)
- **Backend**: FastAPI + WebSockets
- **Frontend**: React + Vite + Tailwind CSS
- **Ticket store**: local JSON file behind a `JiraClient` protocol
  (real Jira REST client plugs in later — see `backend/app/jira/jira_client.py`)

## Prerequisites

1. **Ollama** — install, then pull the model:
   ```powershell
   winget install Ollama.Ollama
   ollama pull llama3.1:8b
   ```
   > The app runs without Ollama (deterministic fallback messages), but the
   > agent won't sound smart until Llama is up.
   >
   > **GPU note (RTX 50-series):** Ollama's GPU discovery can fail on
   > Blackwell cards. If `ollama ps` shows `100% CPU`, copy the DLLs from
   > `%LOCALAPPDATA%\Programs\Ollama\lib\ollama\cuda_v13\` into
   > `%LOCALAPPDATA%\Programs\Ollama\lib\ollama\` and restart Ollama.

2. **Python 3.11+** and **Node 18+**

## Run

Three processes, three terminals:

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

Open http://localhost:5173 — click **Estimate** on a ticket, join with a name
(check "I'm the Scrum Master" for one participant), start voting, and watch the
agent drive the session.

## Configuration

All knobs live in `.env` files — no code edits needed:

- **`backend/.env`** — `SERVER_PORT`, `CORS_ORIGINS`, `TICKETS_FILE`,
  `OLLAMA_BASE_URL`, `OLLAMA_MODEL` (see `backend/.env.example`)
- **`frontend/.env`** — `VITE_PORT`, `VITE_BACKEND_URL`
  (see `frontend/.env.example`)

## Flow

`lobby → voting → revealed → proposed → committed`

1. SM starts the round — agent presents the ticket
2. Team votes Fibonacci cards over WebSocket
3. Agent reveals votes, comments on spread, proposes estimate (avg → nearest Fibonacci)
4. SM approves (or adjusts) → `story_points` + a comment are written to
   `backend/data/tickets.json`

## Swapping in real Jira

Implement `JiraRestClient` in `backend/app/jira/jira_client.py` (same 5 methods
as `LocalTicketStore`) and instantiate it in `backend/app/main.py`. No agent or
UI changes needed.
