// Copyright (C) 2026 PokerPilot contributors
// SPDX-License-Identifier: AGPL-3.0-only
import type { RoundState, SessionState, Ticket } from '../types'

// every interactive panel speaks the same one-method protocol —
// Room owns the socket, children just describe the action
export type Send = (payload: object) => void

// accept a raw session ID or a pasted invite link — people share both
export function parseSessionId(input: string): string | null {
  const m = input.match(/[?&]session=([\w-]+)/)
  const id = (m ? m[1] : input).trim()
  return id || null
}

export interface SessionStats {
  // closed rounds — the "covered" list in the summary
  covered: RoundState[]
  // closed AND committed — an estimate actually reached Jira
  committed: RoundState[]
  totalSP: number
  // tickets that arrived already estimated — a different kind of
  // "done": no round needed unless the SM re-estimates
  preSet: Ticket[]
  preSetSP: number
  devCount: number
  smCount: number
}

export function sessionStats(state: SessionState): SessionStats {
  const covered = Object.values(state.rounds).filter((r) => r.closed)
  const committed = covered.filter((r) => r.committed)
  const totalSP = committed.reduce(
    (s, r) => s + (r.proposed_points ?? 0),
    0
  )
  // a committed round on a pre-set ticket counts under committed, not here
  const preSet = state.tickets.filter(
    (t) => t.story_points != null && !state.rounds[t.key]?.committed
  )
  const preSetSP = preSet.reduce((s, t) => s + (t.story_points ?? 0), 0)
  const devCount = state.participants.filter(
    (p) => !p.is_scrum_master
  ).length
  return {
    covered,
    committed,
    totalSP,
    preSet,
    preSetSP,
    devCount,
    smCount: state.participants.length - devCount,
  }
}

// the SM-edited comment is only sent when it still belongs to THIS
// proposal — a stale draft from an earlier round must never post
// verbatim onto the next ticket. The key ties the draft to the exact
// proposal text it was written for.
export function commentDraftKey(round: RoundState | null): string {
  return round ? `${round.ticket_key}:${round.proposed_comment ?? ''}` : ''
}
