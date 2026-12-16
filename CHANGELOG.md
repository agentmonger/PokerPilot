# Changelog

All notable changes to PokerPilot. Format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Added

- NL→JQL translation cache — repeated "ask AI" backlog searches skip
  the model entirely (exact-normalized matching; config changes
  invalidate automatically)

## [v0.1.0] — 2025-12-13

First public release. AGPL-3.0.

### Added

- Planning poker sessions over WebSocket — invite link, SM-gated joins,
  role delegation, kick
- ReAct facilitator agent (LangGraph + Ollama, default `llama3.1:8b`):
  presents tickets, moderates discussion, answers questions, whispers
  participants who haven't voted
- Discussion-first rounds — cards hidden during refining, Fibonacci
  reveal, vote-spread analysis, consensus estimate proposal
- Field-edit extraction — "change the title to…" in chat → batch-review
  modal → one submit writes approved edits back to Jira
- Estimate + comment write-back to Jira Cloud (SM approval required)
- Natural-language backlog search ("ask AI") and raw JQL
- Private 1:1 channel with the facilitator (`/pm …`)
- Voice input via faster-whisper (optional)
- `DEMO_MODE` canned ticket store — `docker compose up` runs the full
  stack with a seeded backlog, no Jira account needed
- Session wrap-up screen — vote superlatives, farewell grounded in
  session facts, credits

### Fixed

- `session_facts` undercounted commits when a session ended right after
  a commit
- Queued votes/messages crashing on closed sockets
