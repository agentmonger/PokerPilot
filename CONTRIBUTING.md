# Contributing to PokerPilot

Thanks for helping build PokerPilot — an AI facilitator for Planning Poker.
This document covers how to get set up, what we expect in a contribution, and
the contributor license terms (required because the project is dual-licensed).

## Getting started

```powershell
# Backend (FastAPI) — Python 3.11+
cd backend
pip install -r requirements.txt
copy .env.example .env          # then edit — Jira credentials required
python -m uvicorn app.main:app --reload --port 8001

# Frontend (React + Vite) — Node 18+
cd frontend
npm install
npm run dev                     # http://localhost:5173
```

An LLM must be reachable for the agent — Ollama by default (`ollama serve`, model `llama3.1:8b`), or any OpenAI-compatible/Anthropic endpoint via `LLM_*` —
there is no offline fallback in app mode.

## Before you open a PR

```bash
cd backend && python -m pytest tests/ -q    # ws-protocol regression suite
cd frontend && npm test                     # vitest
cd frontend && npx tsc --noEmit             # typecheck
```

- Keep changes focused — one concern per PR.
- If you change a WebSocket action or phase behavior, add a scenario to
  `backend/tests/`.
- Match existing style; don't reformat unrelated code.
- Never commit `.env` files, secrets, or machine-specific config.

## Reporting bugs & requesting features

- **Bugs**: open an issue with repro steps, expected vs actual behavior, and
  your environment (OS, Python/Node versions, LLM provider/model).
- **Features**: open an issue or GitHub Discussion first so we can agree on
  direction before you write code.
- **Security**: do NOT open a public issue — see `SECURITY.md`.

## Contributor License Agreement (CLA)

PokerPilot is dual-licensed: **AGPL-3.0** for open-source use, plus a
commercial license for companies that want to embed or re-brand it without
AGPL obligations. For the commercial license to work, the maintainer must be
able to relicense the whole codebase — including contributions.

By submitting a pull request or otherwise contributing to this repository,
you agree that:

1. **Your contribution is licensed to the project under AGPL-3.0**, like
   the rest of the codebase, so all users keep their AGPL rights.
2. **You grant the PokerPilot maintainer (the `habeshaschool` GitHub
   account owner) a perpetual, worldwide, non-exclusive, royalty-free,
   irrevocable license to use, modify, sublicense, and relicense your
   contribution under any terms**, including commercial/proprietary
   licenses, without further compensation or approval.
3. **You represent that the contribution is your original work** (or that
   you have permission to submit it, e.g. from your employer) and that you
   are legally able to grant the rights above.

If you can't agree to these terms, please don't submit code — issue reports,
docs feedback, and discussions are still welcome.

> Maintainers: we may automate signature collection with the free
> **CLA Assistant** GitHub bot. The terms above are the operative agreement
> either way.

## Style notes

- Python: FastAPI backend. Blocking Jira/LLM calls go through
  `asyncio.to_thread` — never call them inline on the event loop.
- TypeScript: strict; the WebSocket protocol types live in
  `frontend/src/types.ts` and must mirror `backend/app/ws.py` actions.
- Commit messages: imperative, focused on *why* (see `git log` for style).
