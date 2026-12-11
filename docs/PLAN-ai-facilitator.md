# Plan: AI-driven facilitation (features 1 & 2)

> **Superseded** — historical plan. Implemented differently: the agent is
> now a ReAct loop (`graph.py`) that decides everything itself via tools
> (`tools.py`) — no `PROPOSED:` parsing, no scripted spread-check. Kept
> for design history.

Goal: move the agent from "reads a script" to "facilitates a session" —
the LLM reasons about the estimate and runs a real discussion loop.
Deterministic code keeps owning rules, phases, validation, persistence.

## Feature 1 — LLM-reasoned estimate

**Today:** `analyze_votes` computes `nearest_fibonacci(mean(votes))` in Python
and asks the LLM only to *word it nicely*. The number is fixed before the
model sees anything.

**Target:** the LLM proposes the number with reasoning.

- New prompt `PROPOSE_PROMPT`: ticket (key, summary, description, labels),
  votes, spread, and any discussion notes → model returns commentary plus a
  line `PROPOSED: <fibonacci>`.
- `graph.py` parses the `PROPOSED:` line; value must be in `FIBONACCI_DECK`,
  else fall back to `propose_estimate()` (the current mean→fibonacci math).
- Fallback path unchanged when Ollama is down.

## Feature 2 — Discussion loop

**Today:** reveal → agent comments once → PROPOSED immediately.

**Target:** reveal → agent asks outliers to justify → humans answer in chat →
agent re-reads the discussion and proposes → PROPOSED.

- New phase `DISCUSSION` between `REVEALED` and `PROPOSED`
  (`SessionPhase` in models.py).
- `_vote`: when all votes are in → `REVEALED`, run agent's *spread-check*:
  - spread >= 5 → agent asks the highest and lowest voters to explain;
    phase → `DISCUSSION`
  - spread < 5 → straight to proposal (skip discussion, no need)
- In `DISCUSSION` phase, `chat` messages are also appended to
  `state.discussion_notes` (new field on `SessionState`) so the agent can
  read the actual reasoning.
- New client action `propose` (SM only, valid in `DISCUSSION` or `REVEALED`)
  → runs the feature-1 proposal with votes + discussion notes → `PROPOSED`.
- Frontend: show a "Get proposal" button for the SM while in
  `DISCUSSION`/`REVEALED`; chat already exists.

## Files touched

- `backend/app/agent/prompts.py` — add `SPREAD_PROMPT`, `PROPOSE_PROMPT`
- `backend/app/agent/graph.py` — `analyze_votes` becomes spread-check +
  separate `propose(ticket, votes, discussion_notes)`
- `backend/app/models.py` — `SessionPhase.DISCUSSION`,
  `SessionState.discussion_notes`
- `backend/app/ws.py` — phase flow, `propose` action, chat→discussion_notes
- `frontend/src/components/Room.tsx` — propose button + phase label
- `frontend/src/types.ts` — phase enum if mirrored

## Rules that stay deterministic

- Phase transitions, who may vote/approve/propose, Fibonacci validation,
  JSON persistence, the mean→fibonacci fallback estimate.
