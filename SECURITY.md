# Security Policy

## Supported Versions

PokerPilot is pre-1.0. Only the latest `main` branch receives security fixes.

| Version | Supported |
| ------- | --------- |
| `main` (latest) | :white_check_mark: |
| older tags/commits | :x: |

## Reporting a Vulnerability

**Please do not open a public issue for security problems.**

Report privately via either channel:

- **GitHub Security Advisories** (preferred): on the repo page →
  *Security* tab → *Report a vulnerability*. This stays private until a fix
  ships.
- **GitHub**: contact the maintainer via the profile on
  github.com/habeshaschool — include "PokerPilot security" in the
  subject.

Please include:

- Description of the vulnerability and its impact
- Steps to reproduce or a proof of concept
- Affected versions/commit, if known

### What to expect

- **Acknowledgment** within 48 hours
- **Initial assessment** within a week — whether we accept the report and a
  rough fix timeline
- **Credit** in the release notes (unless you'd rather stay anonymous)

We follow coordinated disclosure: we ask that you keep the report private
until we've shipped a fix or mutually agreed on a timeline.

## Scope notes

PokerPilot handles Jira credentials (`JIRA_API_TOKEN`) and connects to a
local LLM (Ollama). We especially care about reports involving:

- Credential or token leakage (logs, error messages, WebSocket payloads,
  browser storage)
- WebSocket authorization bypasses (acting as the Scrum Master without the
  role, reading private whispers/`/pm` channels, joining without approval)
- JQL or prompt-injection paths that write to Jira without SM approval
- Any path that lets one session read or mutate another session's data

## Configuration hardening (self-hosters)

- Never commit `.env` — it's gitignored; `.env.example` is the template.
- `CORS_ORIGINS` in `backend/.env` should list only your frontend origin(s).
- The backend binds to localhost by default; if you expose it, put it behind
  TLS and restrict `CORS_ORIGINS`.
