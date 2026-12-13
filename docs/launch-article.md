---
title: "I built an AI Scrum Master that runs 100% locally — your backlog never leaves your machine"
published: false
tags: ai, opensource, llm, agile
cover_image: https://raw.githubusercontent.com/agentmonger/PokerPilot/main/docs/social-preview.png
---

Every AI dev tool I try wants the same thing: my code, my tickets, my
conversations — shipped to someone else's API. For a personal side
project, fine. For a real team's sprint backlog? That's a conversation
with your security team that nobody enjoys.

So I built **PokerPilot**: a planning-poker app where a *local* Llama 3.1
model acts as the Scrum Master. It runs the session, moderates the
discussion, and writes the approved estimate back to Jira. The model runs
on your hardware via Ollama. Nothing leaves the machine.

![PokerPilot demo](https://raw.githubusercontent.com/agentmonger/PokerPilot/main/docs/demo.gif)

## What it actually does

A session looks like this:

1. **Create a session, share the invite link.** Teammates join as voters;
   the Scrum Master approves each join.
2. **Pull tickets from Jira** — JQL if you're precise, plain English if
   you're not. "open stories in the payment service" works.
3. **Discuss first, cards hidden.** Nobody anchors. The agent presents
   the ticket, answers questions about it, and captures every "hey,
   change the title to…" the team throws out.
4. **Batch review of edits.** Requested field changes don't go to Jira
   silently — they're extracted into one modal the SM reviews, edits,
   and submits.
5. **Vote, reveal, proposal.** The agent sees the spread *and* the
   discussion, then proposes an estimate with reasoning. The SM can
   approve it or adjust to any card value.
6. **Commit.** Points plus a Jira comment summarizing the consensus are
   written back — again, only after a human clicks approve.

The principle running through it: **the agent facilitates, humans
decide.** Every write to Jira goes through an explicit review step.

## Under the hood

- **FastAPI + WebSockets** on the backend — the whole session is
  real-time, votes broadcast instantly
- **React + Vite + Tailwind** on the frontend
- **LangGraph ReAct agent** on `llama3.1:8b` via Ollama — it has tools:
  read tickets, propose field edits, draft commit comments, propose
  estimates, and send private "whisper" messages to individual
  participants. The model is a single env var — swap to `qwen2.5:14b`
  for smarter-but-slower or `llama3.2:3b` for lighter hardware
- **Jira REST API** — but behind a `JiraClient` protocol, which turned
  out to be the most useful seam in the codebase (more on that below)
- **faster-whisper** for optional voice input — talk to the facilitator
  instead of typing

The honest part: an 8-billion-parameter model is not GPT-4. It
occasionally proposes a weird estimate, and once I watched it call a
tool wrong, get the error back, explain the mistake to the room, and
retry correctly — which was both alarming and weirdly charming. The
design leans into this: the agent proposes, humans dispose. Where it's
good is exactly where you want it — keeping discussion moving, tracking
who hasn't voted, remembering what was said, never getting bored.

## Try it without a Jira account

The `JiraClient` protocol enabled my favorite feature: **DEMO_MODE**.
The backend can swap the real Jira client for an in-memory store seeded
with a realistic backlog. One command:

```bash
git clone https://github.com/agentmonger/PokerPilot
cd PokerPilot
docker compose up
# → http://localhost:8080
```

That gets you the full app — Ollama, model pull, backend, frontend —
with demo tickets, so you can run a whole refinement round before
deciding whether it deserves a place near your real Jira. When it does:
`JIRA_DOMAIN`, `JIRA_EMAIL`, and `JIRA_API_TOKEN` in `backend/.env` are
the only credentials it asks for.

## Why open source (AGPL)

Two reasons. First, this is a tool that touches your backlog — you
should be able to read every line that touches it. Second, the
interesting future work (custom facilitation personalities, different
estimation scales, other trackers) benefits more from forks and PRs
than from a walled garden. AGPL means improvements flow back.

## What's next

Near-term: richer facilitation (the agent already whispers nudges to
quiet participants), more tracker integrations behind the same
protocol, and multi-user voting UX polish.

Longer-term this is the first app under **AgentMonger** — a small
umbrella for local-first agent tools. Same philosophy throughout: the
agent does the tedious facilitation work; a human keeps the authority.

**Repo:** https://github.com/agentmonger/PokerPilot
**Release:** v0.1.0, with a 2-minute MP4 demo attached

Stars, issues, and harsh code reviews all welcome. If you run it
against a real backlog, I'd genuinely love to hear how the little model
did.
