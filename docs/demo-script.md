# 90-second demo video script

Record in **DEMO_MODE** (`docker compose up` or `DEMO_MODE=1`) — the
canned DEMO-* backlog means no real Jira data on screen. Aim for ~90s;
trim pauses, don't explain config.

| Time | On screen | Narration |
|---|---|---|
| 0:00–0:08 | Landing page, click **Create session** | "PokerPilot is planning poker where the facilitator is a local LLM — no sprint data leaves your machine." |
| 0:08–0:18 | Room loads; copy the invite link; open an incognito tab, join as "dev", show the **Accept** prompt, accept | "Invite your team — joins are gated by the Scrum Master." |
| 0:18–0:30 | Search box: type `status = "Refinement"` (or Ask AI: "show me the stories"), pick DEMO-1 **Discuss** | "Pull tickets straight from your backlog — JQL or plain English." |
| 0:30–0:50 | Cards are hidden. In chat, as dev: "the title should mention enterprise SSO" and "does this cover Okta?" — show the agent answer; SM clicks **Review changes** (pulse or manual) → batch modal → Submit | "You discuss first — cards stay hidden so nobody anchors. The agent answers questions AND captures ticket edits for one batch review." |
| 0:50–1:05 | SM clicks **Start estimating**; dev votes 5, SM votes 8; reveal; agent comments on the spread and proposes 5 | "Vote, and the agent weighs the spread plus what was actually said — then proposes." |
| 1:05–1:15 | SM clicks **Approve** → `committed`; ticket peek shows story points + the comment | "Approve, and it writes back to Jira — points and a comment." |
| 1:15–1:25 | `/pm what did we just estimate?` whisper answer; quick pan of session summary | "It also whispers — private questions stay private." |
| 1:25–1:30 | Title card: logo + `docker compose up` + GitHub URL | "Local Llama. Real Jira. One command to try it." |

## Recording notes

- Browser at 100% zoom, 1280×720; hide bookmarks bar.
- Ollama warm: run one agent turn first so responses aren't cold-slow.
- The agent's phrasing varies — narrate *what* it did, not exact words.
- If a take goes sideways, restart the backend — DemoStore resets.
- Export GIF for README (~720p, <10 MB) + full MP4 for README/dev.to.
