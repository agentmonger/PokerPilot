"""LangGraph Scrum Master agent.

Graph: present -> analyze -> propose  (invoked at session phase transitions)

The LLM (Ollama / Llama 3.1) is optional at runtime: if Ollama is not
running, every node falls back to a deterministic heuristic so the app
still works end-to-end.
"""
from __future__ import annotations

import os
import re
import statistics
from typing import Optional, TypedDict

from langgraph.graph import END, START, StateGraph

from app.agent.prompts import (
    CHAT_PROMPT,
    FACILITATE_PROMPT,
    PROPOSE_PROMPT,
    SPREAD_PROMPT,
)
from app.models import FIBONACCI_DECK, Ticket

# ---------------------------------------------------------------------------
# LLM access (lazy, optional)
# ---------------------------------------------------------------------------

_llm = None
_llm_checked = False


def _get_llm():
    """Return a ChatOllama client, or None if Ollama is unreachable."""
    global _llm, _llm_checked
    if _llm_checked:
        return _llm
    _llm_checked = True
    try:
        from langchain_ollama import ChatOllama

        base_url = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
        model = os.getenv("OLLAMA_MODEL", "llama3.1:8b")
        candidate = ChatOllama(model=model, base_url=base_url, temperature=0.3)
        # cheap probe — raises if Ollama is down
        candidate.invoke("ping")
        _llm = candidate
    except Exception:
        _llm = None
    return _llm


def _chat(prompt: str) -> Optional[str]:
    llm = _get_llm()
    if llm is None:
        return None
    try:
        resp = llm.invoke(prompt)
        return resp.content if isinstance(resp.content, str) else str(resp.content)
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Heuristics (also used to compute the proposed estimate for the LLM prompt)
# ---------------------------------------------------------------------------

def nearest_fibonacci(value: float) -> int:
    return min(FIBONACCI_DECK, key=lambda f: abs(f - value))


def propose_estimate(votes: list[int]) -> int:
    if not votes:
        return 0
    return nearest_fibonacci(statistics.mean(votes))


# ---------------------------------------------------------------------------
# LangGraph state machine
# ---------------------------------------------------------------------------

class AgentState(TypedDict, total=False):
    ticket: Ticket
    votes: dict[str, int]          # voter -> points
    opening_message: str           # facilitate node output
    discussion: str                # analyze/propose node output
    proposed_points: int           # propose node output
    needs_discussion: bool         # analyze node: wide spread, outliers asked


def _facilitate(state: AgentState) -> dict:
    t: Ticket = state["ticket"]
    labels = ", ".join(t.labels) or "none"
    llm_text = _chat(
        FACILITATE_PROMPT.format(
            key=t.key, summary=t.summary, type=t.type.value,
            labels=labels, description=t.description,
        )
    )
    fallback = (
        f"Let's estimate {t.key}: {t.summary}. "
        f"Consider complexity, unknowns, and effort. Cards are open — "
        f"cast your vote when ready."
    )
    return {"opening_message": llm_text or fallback}


SPREAD_THRESHOLD = 5


def _vote_str(votes: dict[str, int]) -> str:
    return ", ".join(f"{v}: {p}" for v, p in votes.items())


def _analyze(state: AgentState) -> dict:
    """Reveal step: wide spread -> ask outliers to justify; else -> propose."""
    t: Ticket = state["ticket"]
    votes = state["votes"]
    values = list(votes.values())
    if not values:
        return {"discussion": "No votes yet — waiting on the team.",
                "proposed_points": 0, "needs_discussion": False}

    spread = max(values) - min(values)
    if spread >= SPREAD_THRESHOLD:
        hi = max(votes, key=votes.get)
        lo = min(votes, key=votes.get)
        llm_text = _chat(
            SPREAD_PROMPT.format(
                key=t.key, summary=t.summary, votes=_vote_str(votes),
                spread=spread, high_voter=hi, high=votes[hi],
                low_voter=lo, low=votes[lo],
            )
        )
        fallback = (
            f"Wide spread ({_vote_str(votes)}). "
            f"{hi}, you said {votes[hi]} — what risk are you seeing? "
            f"{lo}, you said {votes[lo]} — what makes it small? "
            f"Talk it out, then I'll propose."
        )
        return {"discussion": llm_text or fallback, "needs_discussion": True}

    return propose(t, votes, [])


def propose(ticket: Ticket, votes: dict[str, int],
            discussion_notes: list[str]) -> dict:
    """LLM-reasoned proposal: model weighs votes + discussion, then
    commits to a Fibonacci number (PROPOSED: N). Falls back to the
    deterministic mean->fibonacci estimate if anything fails."""
    t = ticket
    values = list(votes.values())
    fallback_points = propose_estimate(values)
    notes = "\n".join(f"- {n}" for n in discussion_notes) or "none yet"

    llm_text = _chat(
        PROPOSE_PROMPT.format(
            key=t.key, summary=t.summary, description=t.description,
            votes=_vote_str(votes), average=statistics.mean(values),
            notes=notes, fallback=fallback_points,
        )
    )
    if llm_text:
        m = re.search(r"PROPOSED:\s*(\d+)", llm_text)
        points = int(m.group(1)) if m else fallback_points
        if points not in FIBONACCI_DECK:
            points = fallback_points
        commentary = re.sub(r"\s*PROPOSED:\s*\d+\s*$", "", llm_text).strip()
        return {
            "discussion": (
                f"{commentary}\n\nI propose **{points}** story points. "
                f"Scrum Master, approve or adjust."
            ),
            "proposed_points": points,
            "needs_discussion": False,
        }

    return {
        "discussion": (
            f"Votes are in ({_vote_str(votes)}). I propose "
            f"**{fallback_points}** story points. "
            f"Scrum Master, approve or adjust."
        ),
        "proposed_points": fallback_points,
        "needs_discussion": False,
    }


_builder = StateGraph(AgentState)
_builder.add_node("facilitate", _facilitate)
_builder.add_node("analyze", _analyze)
_builder.add_edge(START, "facilitate")
_builder.add_edge("facilitate", "analyze")
_builder.add_edge("analyze", END)

graph = _builder.compile()


# ---------------------------------------------------------------------------
# Public API used by the WS layer
# ---------------------------------------------------------------------------

def run_agent(ticket: Ticket, votes: dict[str, int]) -> AgentState:
    """Run the full present->analyze->propose pipeline."""
    return graph.invoke({"ticket": ticket, "votes": votes})


def analyze_votes(ticket: Ticket, votes: dict[str, int]) -> AgentState:
    """Reveal step only: analyze votes and propose points.

    Skips the facilitate node so the LLM isn't asked to regenerate an
    opening message that would be thrown away."""
    return _analyze({"ticket": ticket, "votes": votes})


def answer_question(ticket: Ticket, question: str) -> str:
    """Free-text Q&A during estimation (LLM with fallback)."""
    llm_text = _chat(
        CHAT_PROMPT.format(
            question=question, key=ticket.key,
            summary=ticket.summary, description=ticket.description,
        )
    )
    if llm_text:
        return llm_text
    return (
        f"Good question about {ticket.key}. Re-check the ticket description "
        f"and acceptance criteria — if it's still unclear, flag it and "
        f"we'll refine before estimating."
    )
