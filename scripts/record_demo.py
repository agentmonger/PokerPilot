"""PokerPilot demo recorder — drives the real UI in DEMO_MODE via
Playwright and records the SM's viewport to webm.

Run with backend (DEMO_MODE=1) + frontend dev server already up:
    python scripts/record_demo.py

Restart the backend first — DemoStore persists writes across sessions,
so a stale store leaks prior takes' edits into the recording.
PP_DEMO_URL overrides the frontend origin (e.g. :8080 for compose).

Two browser contexts: SM (recorded, with captions) + dev (actions only).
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
    sm = sm_ctx.new_page()
    dev = dev_ctx.new_page()

    try:
        # ---- title ----
        sm.goto(BASE)
        beat(sm, "PokerPilot — an AI Scrum Master that runs locally on Llama", 3.5)

        # ---- create + join ----
        beat(sm, "Create a session — you're its Scrum Master", 1.5)
        sm.get_by_text("Create session — as Scrum Master").click()
        sm.get_by_placeholder("Your name").wait_for(timeout=20000)
        sm.get_by_placeholder("Your name").fill("boss")
        sm.get_by_role("button", name="Join").click()
        sm.get_by_placeholder(
            re.compile("Plain English or JQL")).wait_for(timeout=20000)
        time.sleep(1)

        # ---- dev joins, SM approves ----
        beat(sm, "Share the invite link — joins wait for SM approval", 2)
        dev.goto(sm.url)
        dev.get_by_placeholder("Your name").fill("dev")
        dev.get_by_role("button", name="Join").click()
        sm.get_by_role("button", name="Accept").wait_for(timeout=20000)
        time.sleep(1)
        sm.get_by_role("button", name="Accept").click()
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
        # dev votes 5 — reveal fires when the team has voted
        dev.get_by_role("button", name="5", exact=True).first.click()
        get_prop = sm.get_by_role("button", name="Get proposal")
        get_prop.wait_for(timeout=30000)
        time.sleep(3)
        beat(sm, "Votes revealed — SM asks the agent for a proposal", 2)
        get_prop.click()

        # ---- approve ---- (proposal is an LLM turn)
        approve = sm.get_by_role("button", name=re.compile(r"Approve \d+ SP"))
        approve.wait_for(timeout=120000)
        beat(sm, "Agent proposed — SM keeps final say", 2.5)
        approve.click()
        time.sleep(8)

        beat(sm, "Committed: points + comment written back to Jira", 3.5)
        beat(sm, "Local Llama · Real Jira · docker compose up", 4)
        beat(sm, "github.com/agentmonger/PokerPilot", 3)
    finally:
        sm.close()
        sm_ctx.close()
        dev.close()
        dev_ctx.close()
        browser.close()
        pw.stop()


if __name__ == "__main__":
    run()
    print("take saved in", OUT)
