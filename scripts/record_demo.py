"""PokerPilot demo recorder — drives the real UI in DEMO_MODE via
Playwright and records the SM's viewport to webm.

Run with backend (DEMO_MODE=1) + frontend dev server already up:
    python scripts/record_demo.py

Restart the backend first — DemoStore persists writes across sessions,
so a stale store leaks prior takes' edits into the recording.
PP_DEMO_URL overrides the frontend origin (e.g. :8080 for compose).

Four browser contexts: SM (recorded, with captions) + three voters
(dev, sam, edge) with distinct votes for a real spread.
LLM beats get generous waits; dead time is trimmed in post.
"""
import os
import re
import time

from playwright.sync_api import sync_playwright

BASE = os.environ.get("PP_DEMO_URL", "http://localhost:5173")
OUT = "demo-take"
W, H = 1280, 720

CAPTION_JS = """(text) => {
  let el = document.getElementById('__cap');
  if (!el) {
    el = document.createElement('div');
    el.id = '__cap';
    el.style.cssText = 'position:fixed;left:0;right:0;bottom:0;z-index:99999;'
      + 'background:rgba(13,17,23,.94);color:#e6edf3;'
      + 'font:600 17px/1.4 system-ui,sans-serif;padding:12px 24px;'
      + 'text-align:center;border-top:1px solid #2ea043;pointer-events:none';
    document.body.appendChild(el);
  }
  el.textContent = text;
}"""


def cap(page, text):
    page.evaluate(CAPTION_JS, text)


def beat(page, text, secs=2.5):
    cap(page, text)
    time.sleep(secs)


def run():
    pw = sync_playwright().start()
    browser = pw.chromium.launch(headless=True)
    sm_ctx = browser.new_context(
        viewport={"width": W, "height": H},
        record_video_dir=OUT,
        record_video_size={"width": W, "height": H},
    )
    dev_ctx = browser.new_context(viewport={"width": W, "height": H})
    sam_ctx = browser.new_context(viewport={"width": W, "height": H})
    edge_ctx = browser.new_context(viewport={"width": W, "height": H})
    sm = sm_ctx.new_page()
    dev = dev_ctx.new_page()
    sam = sam_ctx.new_page()
    edge = edge_ctx.new_page()

    try:
        # ---- title ----
        sm.goto(BASE)
        beat(sm, "Meet Pilot — an AI Scrum Master that runs locally on Llama", 3.5)

        # ---- create + join ----
        beat(sm, "Create a session — you're its Scrum Master", 1.5)
        sm.get_by_role("button", name="Create a session").click()
        sm.get_by_placeholder("Your name").wait_for(timeout=20000)
        sm.get_by_placeholder("Your name").fill("boss")
        sm.get_by_role("button", name="Join").click()
        sm.get_by_placeholder(
            re.compile("Plain English or JQL")).wait_for(timeout=20000)
        time.sleep(1)

        # ---- voters join, SM approves each ----
        beat(sm, "Share the invite link — joins wait for SM approval", 2)
        for page, name in ((dev, "dev"), (sam, "sam"), (edge, "edge")):
            page.goto(sm.url)
            page.get_by_placeholder("Your name").fill(name)
            page.get_by_role("button", name="Join").click()
            accept = sm.get_by_role("button", name="Accept")
            accept.wait_for(timeout=20000)
            accept.click()
            time.sleep(1.5)

        # ---- search ----
        beat(sm, "Pull tickets from Jira — JQL or plain English", 2)
        box = sm.get_by_placeholder(re.compile("Plain English or JQL"))
        box.fill('status = "Refinement"')
        box.press("Enter")
        sm.get_by_text("DEMO-1").first.wait_for(timeout=20000)
        time.sleep(1)

        # ---- discuss (refining) ----
        beat(sm, "Discuss first — cards stay hidden, nobody anchors", 2)
        sm.get_by_role("button", name="Discuss").first.click()
        # agent presents the ticket (LLM turn — generous wait)
        sm.locator("text=refining").first.wait_for(timeout=20000)
        time.sleep(18)

        dev.get_by_placeholder(re.compile("Chat as")).fill(
            "change the title to 'Sign in with enterprise SSO (Okta)'")
        dev.get_by_placeholder(re.compile("Chat as")).press("Enter")
        time.sleep(14)
        sam.get_by_placeholder(re.compile("Chat as")).fill(
            "how does this work with our existing session handling?")
        sam.get_by_placeholder(re.compile("Chat as")).press("Enter")
        time.sleep(10)
        edge.get_by_placeholder(re.compile("Chat as")).fill(
            "does the login redirect need rate limiting?")
        edge.get_by_placeholder(re.compile("Chat as")).press("Enter")
        time.sleep(10)
        sm.get_by_placeholder(re.compile("Chat as")).fill(
            "does this cover Okta?")
        sm.get_by_placeholder(re.compile("Chat as")).press("Enter")
        time.sleep(18)

        # ---- review captured edits ----
        beat(sm, "Requested ticket edits are captured → one batch review", 2)
        for attempt in range(2):
            sm.get_by_role(
                "button",
                name=re.compile("Review changes|Ready for review"),
            ).click()
            found = sm.get_by_text(
                "Field changes — edit freely, ✕ drops a row")
            nothing = sm.get_by_text(
                "No field changes detected in the discussion.")
            try:
                found.wait_for(timeout=90000)
                break
            except Exception:
                if attempt == 1:
                    raise
                # extraction found nothing — close modal, ask clearer
                sm.locator("div.fixed.inset-0 button").first.click()
                time.sleep(1)
                sm.get_by_placeholder(re.compile("Chat as")).fill(
                    "please update the summary to mention enterprise SSO")
                sm.get_by_placeholder(re.compile("Chat as")).press("Enter")
                time.sleep(15)
        time.sleep(2)
        sm.get_by_role("button", name="Submit changes").click()
        sm.get_by_text(
            re.compile("Updated|Could not write|Rejected")).wait_for(
            timeout=90000)
        time.sleep(4)
        # the result renders inside the modal — close it to reach the
        # round controls again
        sm.locator("div.fixed.inset-0 button").first.click()
        time.sleep(1)

        # ---- estimate ----
        beat(sm, "Vote — the agent weighs spread + discussion, proposes", 2)
        sm.get_by_role("button", name=re.compile("stimat")).click()
        # spread of votes — reveal fires when the team has voted
        dev.get_by_role("button", name="5", exact=True).first.click()
        sam.get_by_role("button", name="8", exact=True).first.click()
        edge.get_by_role("button", name="3", exact=True).first.click()
        # the estimate click starts an agent turn that holds the session
        # lock — the three votes queue behind it, so the reveal (and the
        # Get proposal button) can lag a slow Ollama turn well past 30s
        get_prop = sm.get_by_role("button", name="Get proposal")
        get_prop.wait_for(timeout=120000)
        time.sleep(3)

        # the agent asks voters to justify the spread — answer it, or it
        # keeps discussing and never converges to a proposal
        beat(sm, "Votes revealed — team explains the spread", 2)
        dev.get_by_placeholder(re.compile("Chat as")).fill(
            "5 — it's a standard Okta integration, nothing exotic")
        dev.get_by_placeholder(re.compile("Chat as")).press("Enter")
        time.sleep(6)
        sam.get_by_placeholder(re.compile("Chat as")).fill(
            "8 — enterprise SSO always has edge cases: IdP config, "
            "JIT provisioning")
        sam.get_by_placeholder(re.compile("Chat as")).press("Enter")
        time.sleep(6)
        edge.get_by_placeholder(re.compile("Chat as")).fill(
            "3 — from QA it's just happy-path login flows to test")
        edge.get_by_placeholder(re.compile("Chat as")).press("Enter")
        time.sleep(25)  # agent digests the reasoning (LLM turn)

        beat(sm, "SM asks the agent for a proposal", 2)
        if get_prop.is_visible():
            get_prop.click()

        # ---- approve ---- (proposal is a multi-call ReAct loop —
        # grows with roster size + discussion history)
        approve = sm.get_by_role("button", name=re.compile(r"Approve \d+ SP"))
        approve.wait_for(timeout=240000)
        beat(sm, "Agent proposed — SM keeps final say", 2.5)
        approve.click()
        # the commit is a multi-call agent turn holding the session lock —
        # end_session would queue behind it, so wait for the round to
        # close (the Approve button unmounts) before wrapping up
        approve.wait_for(state="detached", timeout=120000)
        time.sleep(3)

        beat(sm, "Committed: points + comment written back to Jira", 3.5)

        # ---- wrap-up ---- SM ends the session; everyone lands on the
        # celebration screen (attendance, superlatives, Pilot's
        # farewell). The modal's note is optional — leaving it blank
        # still gets the LLM/fallback line.
        beat(sm, "End the session — Pilot writes the send-off", 2)
        sm.get_by_role("button", name="End session").first.click()
        modal = sm.locator("div.fixed.inset-0")
        modal.get_by_placeholder(
            re.compile("Great sprint planning")).fill(
            "crisp estimates team — see you at standup")
        modal.get_by_role("button", name="End session").click()
        # farewell is an LLM call (bounded) + broadcast + render
        sm.get_by_text("With thanks to").wait_for(timeout=30000)
        beat(sm, "The wrap-up — credits, superlatives, Pilot's farewell", 6)

        beat(sm, "Local Llama · Real Jira · docker compose up", 4)
        beat(sm, "github.com/agentmonger/PokerPilot", 3)
    finally:
        for ctx in (sm_ctx, dev_ctx, sam_ctx, edge_ctx):
            ctx.close()
        browser.close()
        pw.stop()


if __name__ == "__main__":
    run()
    print("take saved in", OUT)
