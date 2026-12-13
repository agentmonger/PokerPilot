# Launch posts — copy-paste ready

Order matters: dev.to article first (it gives every post a deeper link),
then Show HN (biggest spike), then Reddit (spread over 2 days to avoid
looking spammy), LinkedIn/X anytime.

---

## 0. dev.to (publish first)

Paste `docs/launch-article.md` into dev.to's editor → flip
`published: true`. The GIF + cover image render from raw GitHub URLs
automatically.

---

## 1. Show HN (post weekday ~8–10am US Eastern — best window)

**Link:** https://github.com/agentmonger/PokerPilot

**Title:**
```
Show HN: PokerPilot – a local-Llama AI Scrum Master for planning poker (writes back to Jira)
```

**First comment (post immediately after submitting — HN culture expects the author to kick off discussion):**
```
Hi HN — I built PokerPilot because every AI dev tool I tried wanted my
team's backlog shipped to someone else's API. This runs the facilitator
on llama3.1:8b via Ollama: it moderates the discussion, captures
requested ticket edits for batch review, reads the vote spread, and
proposes an estimate. Every Jira write goes through explicit human
approval — the agent facilitates, humans decide.

Stack: FastAPI + WebSockets, React, LangGraph ReAct agent, Jira REST
behind a protocol (DEMO_MODE swaps in an in-memory store — `docker
compose up` gives you a full demo at localhost:8080, no Jira needed).

Honest caveat: an 8B model isn't GPT-4 — it proposes, humans dispose.
Happy to answer anything.
```

---

## 2. r/LocalLLaMA (tech-heavy angle — post a day after Show HN)

**Title:**
```
I wired llama3.1:8b into a LangGraph ReAct loop that facilitates real planning-poker sessions — discussion, vote spread, estimate proposals, Jira write-back. Fully local.
```

**Body:**
```
Repo: https://github.com/agentmonger/PokerPilot
2-min demo video attached to the v0.1.0 release.

The agent gets tools: read tickets, propose field edits, draft commit
comments, propose estimates, and DM ("whisper") participants who
haven't voted. It moderates discussion with cards hidden, extracts
every "change the title to X" into a batch-review modal, then proposes
a consensus estimate after reveal.

Honest notes for this crowd:

* An 8B model does fine at facilitation — tracking who voted, summarizing
  discussion, drafting comments — and is occasionally confidently wrong
  on estimates. Design leans on that: the human SM approves or adjusts
  everything before it hits Jira.
* Watched it call a tool wrong, get the error, explain the mistake to the
  room, and retry correctly. ReAct doing ReAct things.
* Model is one env var (OLLAMA_MODEL) — qwen2.5:14b works if you want a
  smarter facilitator, llama3.2:3b if you want it lighter.

`docker compose up` runs the whole thing with a seeded demo backlog —
no Jira account needed. AGPL.
```

---

## 3. r/scrum + r/agile (role-focused, not tech — softer sell)

**Title:**
```
I built an open-source planning poker app where an AI acts as the facilitator — curious what SMs think
```

**Body:**
```
Repo: https://github.com/agentmonger/PokerPilot (demo GIF in the README)

It runs the parts of refinement that eat the clock: presents the ticket,
keeps discussion going with cards hidden (no anchoring), tracks who
hasn't voted, and after reveal proposes an estimate with reasoning from
the spread + discussion. You approve or adjust — it never writes to Jira
without your click.

Also captures "hey, fix the title" requests into a batch-review modal so
the ticket gets refined while you talk.

It's local + open source (the facilitator is a local Llama model — no
sprint data to a third-party API) and there's a demo mode: `docker
compose up`, no Jira needed.

Genuine question for actual SMs: where would an agent like this get in
your way vs. actually help?
```

*(That last question line is doing work — it invites practitioners to
engage instead of scroll past an ad.)*

---

## 4. r/selfhosted (infra angle)

**Title:**
```
PokerPilot — self-hosted planning poker with a local-LLM facilitator (Ollama + docker compose)
```

**Body:**
```
https://github.com/agentmonger/PokerPilot — AGPL, single `docker
compose up` gets you the stack: Ollama + llama3.1:8b, FastAPI/WebSockets
backend, React frontend behind nginx.

Real-time sessions over invite links, Jira integration (or built-in
demo store — ships with DEMO_MODE=1 in the compose file so it runs with
zero external accounts). The facilitator is a LangGraph ReAct agent on
your own GPU/CPU — nothing leaves the host.

Voice input via faster-whisper included. ~1.2MB demo video on the
v0.1.0 release if you want the 2-minute tour first.
```

---

## 5. LinkedIn

```
I just open-sourced PokerPilot — a planning-poker app where a locally-
running Llama 3.1 model acts as the Scrum Master.

It facilitates the session: moderates ticket discussion with cards
hidden, captures requested edits for batch review, weighs the vote
spread, proposes a consensus estimate — and a human SM approves every
write before it reaches Jira.

The design principle: the agent facilitates, humans decide. And since
the model runs on your own hardware via Ollama, your backlog never
touches a third-party AI API.

docker compose up → full demo, no Jira account needed.

Repo: https://github.com/agentmonger/PokerPilot
Built with Llama 🦙

#opensource #agile #scrum #ai #llm
```

---

## 6. X / Twitter (single post + optional reply-thread)

```
I built an AI Scrum Master that runs 100% locally 🐙

llama3.1:8b facilitates your refinement — moderates discussion, captures
ticket edits for review, reads the vote spread, proposes the estimate.

Human approves everything before Jira. Your backlog never leaves your
machine.

docker compose up → instant demo
github.com/agentmonger/PokerPilot
```

---

## Posting checklist per channel

- [ ] dev.to publish → grab the article URL
- [ ] Show HN (weekday 8–10am ET) → repo link → paste first comment fast
- [ ] r/LocalLLaMA (next day)
- [ ] r/scrum + r/agile (day after that — space Reddit posts out)
- [ ] r/selfhosted (same day as scrum OK — different audience)
- [ ] LinkedIn + X anytime
- [ ] Reply to EVERY comment within hours — that's the early moat
- [ ] If a post gets traction, add the article URL in a follow-up comment
