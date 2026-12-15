// Copyright (C) 2026 PokerPilot contributors
// SPDX-License-Identifier: AGPL-3.0-only
import type { RoundState, SessionState, Ticket } from '../types'

// every interactive panel speaks the same one-method protocol —
// Room owns the socket, children just describe the action
export type Send = (payload: object) => void

// the facilitator's persona — one name/identity everywhere the agent
// speaks, so it reads as a participant, not an anonymous log. 🧑‍✈️ is
// the literal pilot and renders consistently across platforms — no red
export const AGENT = { name: 'Pilot', emoji: '🧑‍✈️' }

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
  // a committed round only flips closed when the SM moves on — ending
  // the session right after a commit still counts it as covered
  const covered = Object.values(state.rounds).filter(
    (r) => r.closed || r.committed
  )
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

// ---- session wrap-up ---------------------------------------------------

// rotating farewells — deterministic per session (hash of the id) so
// the headline varies across sessions yet every participant in the
// same room sees the same send-off. Extend the list freely — more
// variety = more memorable.
const FAREWELLS: string[] = [
  'Session complete!',
  'Backlog conquered!',
  'Estimation champions!',
  'Sprint legends at work!',
  'Points well argued!',
  'Consensus achieved!',
  'Cards down — well played!',
  'Story points: settled!',
]

// markdown recap for the wrap-up — sprint notes / Slack paste. Tables
// carry the estimates; notes + superlatives carry the highlights. A
// round on a ticket that left the bucket still rows on its key alone.
export function wrapUpMarkdown(
  sessionId: string,
  state: SessionState,
  names: string[],
  message: string | null
): string {
  const stats = sessionStats(state)
  const byKey = new Map(state.tickets.map((t) => [t.key, t]))
  const sm =
    state.participants.find((p) => p.is_scrum_master)?.name ?? '—'
  const cell = (s: string) => s.replace(/\|/g, '\\|')
  const link = (t: Ticket | undefined, key: string) =>
    t?.url ? `[${key}](${t.url})` : key

  const lines: string[] = [
    `# Planning poker recap — ${sessionId}`,
    '',
    `*${new Date().toISOString().slice(0, 10)} · Scrum Master: ${sm}*`,
    '',
  ]

  if (stats.committed.length > 0) {
    lines.push(
      '## Estimates',
      '',
      '| Ticket | Summary | SP |',
      '| --- | --- | --- |'
    )
    for (const r of stats.committed) {
      const t = byKey.get(r.ticket_key)
      lines.push(
        `| ${link(t, r.ticket_key)} | ${cell(t?.summary ?? '—')} | ` +
          `**${r.proposed_points ?? '?'}** |`
      )
    }
    lines.push(
      '',
      `**${stats.totalSP} story points committed** across ` +
        `${stats.committed.length} ticket` +
        `${stats.committed.length === 1 ? '' : 's'}.`,
      ''
    )
  }

  if (stats.preSet.length > 0) {
    lines.push('### Already estimated — skipped the deck', '')
    for (const t of stats.preSet) {
      lines.push(`- ${link(t, t.key)} — ${cell(t.summary)} — ${t.story_points} SP`)
    }
    lines.push('')
  }

  const noted = stats.covered.filter(
    (r) => r.discussion_notes.length > 0
  )
  if (noted.length > 0) {
    lines.push('## Discussion notes', '')
    for (const r of noted) {
      for (const n of r.discussion_notes) {
        lines.push(`- **${r.ticket_key}** — ${n}`)
      }
    }
    lines.push('')
  }

  const sups = sessionSuperlatives(state)
  if (sups.length > 0) {
    lines.push('## Highlights', '')
    for (const s of sups) {
      lines.push(`- ${s.title}: **${s.name}**`)
    }
    lines.push('')
  }

  lines.push(`## Team (${names.length})`, '', names.join(', '), '')
  if (message) {
    lines.push(`> ${message}`, '')
  }
  return lines.join('\n').trimEnd() + '\n'
}

// cheap string hash — enough for a deterministic pick, not security
function _hash(s: string): number {
  let h = 0
  for (let i = 0; i < s.length; i++) {
    h = (h * 31 + s.charCodeAt(i)) | 0
  }
  return Math.abs(h)
}

export interface FloatSpot {
  key: string
  text: string
  seed: number
  rep: number // which copy of this item — staggers the animation delay
  left: number // viewport %
  top: number // viewport %
}

// seeded scatter for the decorative floating text (entry backdrop,
// wrap-up names) — each item gets `reps` spots that look random but
// render deterministically, so no JS timer or state is involved.
// edgesOnly pins spots to the side margins + top/bottom bands so
// floats never drift across the centered form text
export function floatSpots(
  items: string[],
  reps = 3,
  edgesOnly = false
): FloatSpot[] {
  return items.flatMap((text, i) =>
    Array.from({ length: reps }, (_, rep) => {
      const seed = i * 31 + rep * 57
      let left = 5 + ((seed * 17) % 86)
      let top = 8 + ((seed * 29) % 78)
      if (edgesOnly) {
        if (rep === 0) {
          left = 3 + (seed % 20) // left margin
          top = 6 + ((seed * 29) % 82)
        } else if (rep === 1) {
          left = 77 + (seed % 18) // right margin
          top = 6 + ((seed * 29) % 82)
        } else {
          left = 10 + ((seed * 17) % 76) // top or bottom band
          top = seed % 2 ? 4 + (seed % 8) : 84 + (seed % 9)
        }
      }
      return { key: `${text}-${rep}`, text, seed, rep, left, top }
    })
  )
}

export function farewellHeadline(sessionId: string): string {
  return FAREWELLS[_hash(sessionId) % FAREWELLS.length]
}

// season by month (northern hemisphere) — drives the celebration's
// falling pieces: ❄ winter · ❀ spring · warm confetti summer · 🍂 autumn
export type Season = 'winter' | 'spring' | 'summer' | 'autumn'
export function currentSeason(now = new Date()): Season {
  const m = now.getMonth()
  if (m === 11 || m <= 1) return 'winter'
  if (m <= 4) return 'spring'
  if (m <= 7) return 'summer'
  return 'autumn'
}

export interface Superlative {
  title: string
  name: string
}

// per-person vote averages across every round that had votes —
// powers the superlatives on the wrap-up screen
function _voteAverages(
  rounds: Record<string, RoundState>
): Map<string, { total: number; count: number }> {
  const acc = new Map<string, { total: number; count: number }>()
  for (const r of Object.values(rounds)) {
    for (const [voter, v] of Object.entries(r.votes)) {
      const a = acc.get(voter) ?? { total: 0, count: 0 }
      a.total += v
      a.count += 1
      acc.set(voter, a)
    }
  }
  return acc
}

// the memorable bits: who aimed high, who played skeptic, which ticket
// split the room. All derived from rounds the session actually ran —
// nothing returned for data that isn't there.
export function sessionSuperlatives(
  state: SessionState
): Superlative[] {
  const out: Superlative[] = []
  const avgs = _voteAverages(state.rounds)
  if (avgs.size >= 2) {
    let optimist = '',
      skeptic = '',
      hi = -Infinity,
      lo = Infinity
    for (const [name, a] of avgs) {
      const avg = a.total / a.count
      if (avg > hi) {
        hi = avg
        optimist = name
      }
      if (avg < lo) {
        lo = avg
        skeptic = name
      }
    }
    out.push({ title: 'Most optimistic', name: optimist })
    if (skeptic !== optimist) {
      out.push({ title: 'The skeptic', name: skeptic })
    }
  }
  // most-debated ticket = the round with the widest vote spread
  let splitKey = '',
    spread = 0
  for (const r of Object.values(state.rounds)) {
    const vs = Object.values(r.votes)
    if (vs.length >= 2) {
      const s = Math.max(...vs) - Math.min(...vs)
      if (s > spread) {
        spread = s
        splitKey = r.ticket_key
      }
    }
  }
  if (splitKey && spread >= 5) {
    out.push({ title: 'Biggest debate', name: splitKey })
  }
  return out
}
