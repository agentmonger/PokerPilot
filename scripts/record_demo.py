"""PokerPilot demo recorder — drives the real UI in DEMO_MODE via
Playwright and records the SM's viewport to webm.

Run with backend (DEMO_MODE=1) + frontend dev server already up:
    python scripts/record_demo.py

Restart the backend first — DemoStore persists writes across sessions,
so a stale store leaks prior takes' edits into the recording.
PP_DEMO_URL overrides the frontend origin (e.g. :8080 for compose).

Four browser contexts: SM (recorded, with captions) + three voters
(dev, sam, edge) with distinct votes for a real spread.
Blocking LLM waits are marked dead() → written to demo-take/cuts.json
→ cut by scripts/trim_demo.py; amber pulse() rings flag new content.
"""
import json
import os
import re
import time
from contextlib import contextmanager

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
    CAPTIONS.append([round(time.monotonic() - T0, 2), text])
    page.evaluate(CAPTION_JS, text)


def beat(page, text, secs=2.5):
    cap(page, text)
    time.sleep(secs)


# ---- attention pulses ---- amber ring overlay. The finder is a JS
# expression RE-EVALUATED every frame — React re-renders replace
# elements mid-pulse, so a captured handle can strand the ring on
# blank space; re-querying keeps it pinned. Cosmetic cue — pulse()
# swallows failures so a missed probe never kills a take.
FOCUS_JS = """([probe, ms]) => {
  const ring = document.createElement('div');
  ring.style.cssText = 'position:fixed;z-index:99998;pointer-events:none;'
    + 'border-radius:12px;'
    + 'box-shadow:0 0 0 3px rgba(251,191,36,.95),0 0 22px rgba(251,191,36,.5);'
    + 'opacity:0;transition:opacity .2s ease-out';
  document.body.appendChild(ring);
  const find = new Function('return (' + probe + ')');
  let alive = true;
  const place = () => {
    if (!alive) return;
    let el = null;
    try { el = find(); } catch (e) {}
    if (el) {
      const r = el.getBoundingClientRect();
      if (r.width || r.height) {
        ring.style.left = (r.left - 5) + 'px';
        ring.style.top = (r.top - 5) + 'px';
        ring.style.width = (r.width + 10) + 'px';
        ring.style.height = (r.height + 10) + 'px';
      }
    }
    requestAnimationFrame(place);
  };
  requestAnimationFrame(place);
  requestAnimationFrame(() => { ring.style.opacity = '1'; });
  setTimeout(() => {
    alive = false;
    ring.style.opacity = '0';
    setTimeout(() => ring.remove(), 250);
  }, ms);
}"""

CAPTIONS = []          # [video_seconds, text] — narration track source

CHATLOG = 'div.flex-1.space-y-3.overflow-y-auto'

# Dead-time spans (video seconds) cut in post by trim_demo.py. Playwright
# can't pause a recording mid-context, so instead each blocking wait is
# bracketed here and ffmpeg drops those ranges from the take.
CUTS = []
T0 = 0.0


@contextmanager
def dead():
    """Bracket a wait that viewers shouldn't have to sit through."""
    t0 = time.monotonic() - T0
    yield
    CUTS.append([round(t0, 2), round(time.monotonic() - T0, 2)])


def pulse(page, probe, ms=1600):
    """probe = a JS expression evaluated every frame that returns the
    element to ring (or null)."""
    try:
        page.evaluate(FOCUS_JS, [probe, ms])
    except Exception:
        pass


def chat_len(page):
    return page.locator(CHATLOG + ' > *').count()


def pulse_new_chat(page, before, timeout=40000):
    """Ring the newest chat bubble once the agent's reply lands —
    call with the log length captured BEFORE the action that
    triggers the reply."""
    try:
        with dead():
            page.wait_for_function(
                "n => document.querySelectorAll("
                + repr(CHATLOG + ' > *')
                + ").length > n",
                arg=before,
                timeout=timeout,
            )
        time.sleep(0.4)  # let the bubble scroll/settle first
    except Exception:
        pass
    pulse(page, "[...document.querySelectorAll('div.flex-1.space-y-3.overflow-y-auto > *')].pop()")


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
    global T0
    T0 = time.monotonic()  # ~when the recorded page starts capturing

    try:
        # ---- title ----
        sm.goto(BASE)
        beat(sm, "Meet Pilot — an AI facilitator on the LLM you choose — "
             "Ollama, OpenAI, or Claude", 4)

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
            # "x joined" toast slides in bottom-center — ring it
            toast = sm.locator('div.fixed.bottom-6')
            try:
                toast.wait_for(timeout=5000)
                pulse(sm, "document.querySelector('div.fixed.bottom-6')", 1400)
            except Exception:
                pass
            time.sleep(1.5)

        # ---- search ----
        beat(sm, "Pull tickets from Jira — JQL or plain English", 2)
        box = sm.get_by_placeholder(re.compile("Plain English or JQL"))
        box.fill('status = "Refinement"')
        box.press("Enter")
        sm.get_by_text("DEMO-1").first.wait_for(timeout=20000)
        pulse(sm, "[...document.querySelectorAll('li')].find(li=>li.textContent.includes('DEMO-1'))")
        time.sleep(1)

        # search hits stage privately for the SM — "+ Add" promotes one
        # into the shared bucket where the Discuss button lives
        beat(sm, "Stage results stay private — pick what the team sees", 2)
        sm.locator("li", has_text="DEMO-1").get_by_role(
            "button", name="+ Add").click()
        sm.get_by_role("button", name="Discuss").first.wait_for(
            timeout=20000)

        # ---- discuss (refining) ----
        beat(sm, "Discuss first — cards stay hidden, nobody anchors", 2)
        n = chat_len(sm)
        sm.get_by_role("button", name="Discuss").first.click()
        # agent presents the ticket (LLM turn — generous wait)
        with dead():
            sm.locator("text=refining").first.wait_for(timeout=20000)
        pulse_new_chat(sm, n)
        time.sleep(4)

        n = chat_len(sm)
        dev.get_by_placeholder(re.compile("Chat as")).fill(
            "please update the summary to 'Sign in with enterprise "
            "SSO (Okta)'")
        dev.get_by_placeholder(re.compile("Chat as")).press("Enter")
        pulse_new_chat(sm, n)
        time.sleep(3.5)
        n = chat_len(sm)
        sam.get_by_placeholder(re.compile("Chat as")).fill(
            "how does this work with our existing session handling?")
        sam.get_by_placeholder(re.compile("Chat as")).press("Enter")
        pulse_new_chat(sm, n)
        time.sleep(3.5)
        n = chat_len(sm)
        edge.get_by_placeholder(re.compile("Chat as")).fill(
            "does the login redirect need rate limiting?")
        edge.get_by_placeholder(re.compile("Chat as")).press("Enter")
        pulse_new_chat(sm, n)
        time.sleep(3.5)
        n = chat_len(sm)
        sm.get_by_placeholder(re.compile("Chat as")).fill(
            "does this cover Okta?")
        sm.get_by_placeholder(re.compile("Chat as")).press("Enter")
        pulse_new_chat(sm, n)
        time.sleep(4)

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
                with dead():
                    found.wait_for(timeout=90000)
                break
            except Exception:
                if attempt == 1:
                    raise
                # extraction found nothing — close modal, ask clearer
                sm.locator("div.fixed.inset-0 button").first.click()
                time.sleep(1)
                sm.get_by_placeholder(re.compile("Chat as")).fill(
                    "update the summary to 'Sign in with enterprise "
                    "SSO (Okta)' and add a 'sso' label")
                sm.get_by_placeholder(re.compile("Chat as")).press("Enter")
                time.sleep(4)
        time.sleep(2)
        sm.get_by_role("button", name="Submit changes").click()
        result = sm.get_by_text(
            re.compile("Updated|Could not write|Rejected"))
        with dead():
            result.wait_for(timeout=90000)
        pulse(sm, "[...document.querySelectorAll('div.fixed.inset-0 *')].find(el=>!el.childElementCount&&/Updated|Could not write|Rejected/.test(el.textContent))")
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
        with dead():
            get_prop.wait_for(timeout=120000)
        # votes are unveiled by now — ring the results card, then the
        # button the SM is about to press
        pulse(sm, "[...document.querySelectorAll('p')].find(p=>p.textContent.trim()==='Votes')?.parentElement", 2200)
        time.sleep(1)
        pulse(sm, "[...document.querySelectorAll('button')].find(b=>b.textContent.includes('Get proposal'))")
        time.sleep(2)

        # the agent asks voters to justify the spread — answer it, or it
        # keeps discussing and never converges to a proposal
        beat(sm, "Votes revealed — team explains the spread", 2)
        dev.get_by_placeholder(re.compile("Chat as")).fill(
            "5 — it's a standard Okta integration, nothing exotic")
        dev.get_by_placeholder(re.compile("Chat as")).press("Enter")
        time.sleep(3)
        sam.get_by_placeholder(re.compile("Chat as")).fill(
            "8 — enterprise SSO always has edge cases: IdP config, "
            "JIT provisioning")
        sam.get_by_placeholder(re.compile("Chat as")).press("Enter")
        time.sleep(3)
        edge.get_by_placeholder(re.compile("Chat as")).fill(
            "3 — from QA it's just happy-path login flows to test")
        edge.get_by_placeholder(re.compile("Chat as")).press("Enter")
        time.sleep(3)  # reply itself is dead()-waited in pulse_new_chat
        pulse_new_chat(sm, chat_len(sm) - 1)

        beat(sm, "SM asks the agent for a proposal", 2)
        if get_prop.is_visible():
            get_prop.click()

        # ---- approve ---- (proposal is a multi-call ReAct loop —
        # grows with roster size + discussion history)
        approve = sm.get_by_role("button", name=re.compile(r"Approve \d+ SP"))
        close_round = sm.get_by_role("button", name="Close round")
        # a fast model can propose AND commit inside one burst — the
        # Approve button never mounts, so accept a self-committed round
        # (Close round button) as a valid outcome too
        with dead():
            for _ in range(300):
                if approve.is_visible() or close_round.is_visible():
                    break
                time.sleep(1)
        if approve.is_visible():
            pulse(sm, "[...document.querySelectorAll('div,span,p')].find(el=>!el.childElementCount&&el.textContent.includes('Agent proposes'))")
            pulse(sm, "[...document.querySelectorAll('button')].find(b=>/Approve [0-9]+ SP/.test(b.textContent))", 2000)
            beat(sm, "Agent proposed — SM keeps final say", 2.5)
            approve.click()
            # the commit is a multi-call agent turn holding the session
            # lock — end_session would queue behind it, so wait for the
            # round to close (the Approve button unmounts)
            with dead():
                approve.wait_for(state="detached", timeout=120000)
        else:
            # self-committed — ring the outcome instead
            pulse(sm, "[...document.querySelectorAll('h2,div,span')].find(el=>/— committed/.test(el.textContent))", 2000)
            beat(sm, "Agent proposed and committed the round", 2.5)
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
        farewell = sm.get_by_text("With thanks to")
        with dead():
            farewell.wait_for(timeout=30000)
        pulse(sm, "[...document.querySelectorAll('div,span,p')].find(el=>!el.childElementCount&&el.textContent.includes('With thanks to'))", 2400)
        beat(sm, "The wrap-up — credits, superlatives, Pilot's farewell", 6)

    finally:
        # spans + caption timestamps land next to the .webm for
        # finish_demo.py — written even if the take dies mid-flow
        os.makedirs(OUT, exist_ok=True)
        with open(os.path.join(OUT, "cuts.json"), "w") as f:
            json.dump(CUTS, f)
        with open(os.path.join(OUT, "captions.json"), "w") as f:
            json.dump(CAPTIONS, f)
        for ctx in (sm_ctx, dev_ctx, sam_ctx, edge_ctx):
            ctx.close()
        browser.close()
        pw.stop()


if __name__ == "__main__":
    run()
    print("take saved in", OUT)
