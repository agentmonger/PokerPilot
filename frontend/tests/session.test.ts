// Edge suite — lib/session.ts: the pure derivations every panel
// shares. Session-id parsing must accept the two shapes users paste
// (raw id, invite link) and reject the rest; stats must never
// double-count a committed round on an already-estimated ticket.
import { describe, expect, it } from 'vitest'
import {
  commentDraftKey,
  parseSessionId,
  sessionStats,
  wrapUpMarkdown,
} from '../src/lib/session'
import type { RoundState, SessionState, Ticket } from '../src/types'

const round = (over: Partial<RoundState> = {}): RoundState => ({
  ticket_key: 'K-1',
  phase: 'voting',
  votes: {},
  discussion_notes: [],
  proposed_points: null,
  proposed_comment: null,
  agent_log: [],
  last_chat_at: null,
  idle_review_sec: 45,
  committed: false,
  closed: false,
  timer_ends_at: null,
  analyzing: false,
  ...over,
})

const ticket = (key: string, sp: number | null = null): Ticket => ({
  key,
  summary: `${key} summary`,
  description: '',
  type: 'Story',
  status: 'To Do',
  assignee: null,
  reporter: null,
  story_points: sp,
  labels: [],
  sprint: null,
  comments: [],
  links: [],
  extra: {},
})

const state = (over: Partial<SessionState> = {}): SessionState => ({
  session_id: 'abc',
  participants: [],
  tickets: [],
  last_query: '',
  active_ticket: null,
  rounds: {},
  agent_log: [],
  delegate_offer: null,
  proposed_changes: [],
  pending: [],
  ...over,
})

describe('parseSessionId', () => {
  it('raw id passes through', () => {
    expect(parseSessionId('abc12345')).toBe('abc12345')
  })

  it('trims whitespace around a raw id', () => {
    expect(parseSessionId('  abc12345  ')).toBe('abc12345')
  })

  it('extracts id from a full invite link', () => {
    expect(
      parseSessionId('http://localhost:5173/?session=abc12345')
    ).toBe('abc12345')
    expect(
      parseSessionId('https://poker.example.com/?session=XY-9_z&x=1')
    ).toBe('XY-9_z')
  })

  it('extracts id when session is not the first param', () => {
    expect(parseSessionId('https://x/?a=1&session=def')).toBe('def')
  })

  it('empty / whitespace input → null (Join stays disabled)', () => {
    expect(parseSessionId('')).toBeNull()
    expect(parseSessionId('   ')).toBeNull()
  })

  it('a link WITHOUT session= falls back to the raw text', () => {
    // garbage in → the whole string becomes the "id"; the backend's
    // 4404 close is what ultimately says no — the parser's job is
    // only to stop empty input
    expect(parseSessionId('https://x/?other=1')).toBe(
      'https://x/?other=1'
    )
  })
})

describe('sessionStats', () => {
  it('empty state → zeros, no lists', () => {
    const s = sessionStats(state())
    expect(s).toMatchObject({
      totalSP: 0,
      preSetSP: 0,
      devCount: 0,
      smCount: 0,
    })
    expect(s.covered).toEqual([])
    expect(s.preSet).toEqual([])
  })

  it('covered = closed rounds; committed sums proposed_points', () => {
    const s = sessionStats(
      state({
        rounds: {
          'K-1': round({
            ticket_key: 'K-1',
            closed: true,
            committed: true,
            proposed_points: 5,
          }),
          'K-2': round({
            ticket_key: 'K-2',
            closed: true,
            committed: false,
          }), // parked
          'K-3': round({ ticket_key: 'K-3' }), // open — not covered
        },
      })
    )
    expect(s.covered.map((r) => r.ticket_key).sort()).toEqual([
      'K-1',
      'K-2',
    ])
    expect(s.totalSP).toBe(5)
  })

  it('a committed-but-not-closed round still counts — sessions can end mid-round', () => {
    const s = sessionStats(
      state({
        rounds: {
          'K-1': round({
            ticket_key: 'K-1',
            committed: true,
            proposed_points: 8,
          }), // committed, never moved on → not closed
        },
      })
    )
    expect(s.covered.map((r) => r.ticket_key)).toEqual(['K-1'])
    expect(s.totalSP).toBe(8)
  })

  it('pre-set tickets count separately — but NOT when a round committed on them', () => {
    const s = sessionStats(
      state({
        tickets: [
          ticket('K-1', 8), // came in estimated AND round committed → counts as committed only
          ticket('K-2', 3), // came in estimated, no round → pre-set
          ticket('K-3'), // unestimated → neither
        ],
        rounds: {
          'K-1': round({
            ticket_key: 'K-1',
            closed: true,
            committed: true,
            proposed_points: 5,
          }),
        },
      })
    )
    expect(s.preSet.map((t) => t.key)).toEqual(['K-2'])
    expect(s.preSetSP).toBe(3)
    expect(s.totalSP).toBe(5) // the commit's 5, not the ticket's 8
  })

  it('participants split into dev vs SM counts', () => {
    const s = sessionStats(
      state({
        participants: [
          { name: 'boss', is_scrum_master: true },
          { name: 'boss2', is_scrum_master: true },
          { name: 'dev', is_scrum_master: false },
        ],
      })
    )
    expect(s.smCount).toBe(2)
    expect(s.devCount).toBe(1)
  })

  it('proposed_points null on a committed round contributes 0', () => {
    const s = sessionStats(
      state({
        rounds: { 'K-1': round({ closed: true, committed: true }) },
      })
    )
    expect(s.totalSP).toBe(0)
  })
})

describe('commentDraftKey', () => {
  it('ties the draft to key + exact proposal text', () => {
    const r = round({
      ticket_key: 'SCRUM-1',
      proposed_comment: 'Votes 3/5/8 — settled on 5.',
    })
    expect(commentDraftKey(r)).toBe('SCRUM-1:Votes 3/5/8 — settled on 5.')
  })

  it('null round or null comment → still stable strings', () => {
    expect(commentDraftKey(null)).toBe('')
    expect(commentDraftKey(round({ proposed_comment: null }))).toBe(
      'K-1:'
    )
  })

  it('different proposal text → different key (stale drafts rejected)', () => {
    const a = round({ proposed_comment: 'first' })
    const b = round({ proposed_comment: 'revised' })
    expect(commentDraftKey(a)).not.toBe(commentDraftKey(b))
  })
})

// ---- wrap-up dynamics ---------------------------------------------------

import {
  currentSeason,
  farewellHeadline,
  floatSpots,
  sessionSuperlatives,
} from '../src/lib/session'

describe('farewellHeadline', () => {
  it('is deterministic per session id — same room, same send-off', () => {
    expect(farewellHeadline('abc123')).toBe(farewellHeadline('abc123'))
  })

  it('varies across sessions and always picks a real farewell', () => {
    const heads = new Set(
      [
        'alpha', 'bravo', 'charlie-7', 'd', 'echo-echo', 'foxtrot99',
        'g', 'hotel-room',
      ].map(farewellHeadline)
    )
    expect(heads.size).toBeGreaterThan(1) // not a constant string
    for (const h of heads) expect(h.length).toBeGreaterThan(3)
  })
})

describe('sessionSuperlatives', () => {
  const voted = (
    key: string,
    votes: Record<string, number>
  ): RoundState => round({ ticket_key: key, votes })

  it('empty session → no superlatives', () => {
    expect(sessionSuperlatives(state())).toEqual([])
  })

  it('one voter → no optimist/skeptic comparison', () => {
    const s = sessionSuperlatives(
      state({ rounds: { 'K-1': voted('K-1', { dev: 5 }) } })
    )
    expect(s).toEqual([])
  })

  it('two voters → optimist + skeptic from averages', () => {
    const s = sessionSuperlatives(
      state({
        rounds: {
          'K-1': voted('K-1', { dev: 8, sam: 2 }),
          'K-2': voted('K-2', { dev: 13, sam: 3 }),
        },
      })
    )
    expect(s).toContainEqual({ title: 'Most optimistic', name: 'dev' })
    expect(s).toContainEqual({ title: 'The skeptic', name: 'sam' })
  })

  it('biggest debate appears only on a wide spread (>=5)', () => {
    const narrow = sessionSuperlatives(
      state({
        rounds: {
          'K-1': voted('K-1', { dev: 5, sam: 3 }), // spread 2
          'K-2': voted('K-2', { dev: 8, sam: 5 }), // spread 3
        },
      })
    )
    expect(narrow.find((s) => s.title === 'Biggest debate')).toBeUndefined()

    const wide = sessionSuperlatives(
      state({
        rounds: {
          'K-1': voted('K-1', { dev: 2, sam: 13 }), // spread 11
          'K-2': voted('K-2', { dev: 5, sam: 8 }),
        },
      })
    )
    expect(wide).toContainEqual({
      title: 'Biggest debate',
      name: 'K-1',
    })
  })

  it('same voter twice → no skeptic (tied averages collapse)', () => {
    const s = sessionSuperlatives(
      state({ rounds: { 'K-1': voted('K-1', { dev: 5, sam: 5 }) } })
    )
    expect(s.find((x) => x.title === 'The skeptic')).toBeUndefined()
    expect(s.find((x) => x.title === 'Most optimistic')).toBeTruthy()
  })
})

describe('floatSpots', () => {
  it('edgesOnly keeps every spot out of the center content column', () => {
    for (const s of floatSpots(['1', '2', '3', '5', '8', '13', '21', '?', '☕'], 3, true)) {
      const inCenter = s.left >= 25 && s.left <= 75 && s.top >= 15 && s.top <= 85
      expect(inCenter).toBe(false)
    }
  })

  it('default mode scatters anywhere — the celebration fills the screen', () => {
    const spots = floatSpots(['a', 'b'])
    expect(spots.length).toBe(6)
    expect(spots.some((s) => s.left >= 25 && s.left <= 75)).toBe(true)
  })
})

describe('currentSeason', () => {
  const season = (m: number) =>
    currentSeason(new Date(2026, m, 15))
  it('maps months to seasons on the right boundaries', () => {
    expect(season(0)).toBe('winter') // Jan
    expect(season(11)).toBe('winter') // Dec wraps the year
    expect(season(2)).toBe('spring') // Mar
    expect(season(4)).toBe('spring') // May — boundary
    expect(season(5)).toBe('summer') // Jun — boundary
    expect(season(7)).toBe('summer') // Aug — boundary
    expect(season(8)).toBe('autumn') // Sep — boundary
    expect(season(10)).toBe('autumn') // Nov
  })
})

describe('wrapUpMarkdown', () => {
  it('renders estimates as a table with SP totals', () => {
    const md = wrapUpMarkdown(
      'abc',
      state({
        participants: [
          { name: 'boss', is_scrum_master: true },
          { name: 'dev', is_scrum_master: false },
        ],
        tickets: [ticket('SCRUM-1'), ticket('SCRUM-2')],
        rounds: {
          'SCRUM-1': round({
            ticket_key: 'SCRUM-1',
            closed: true,
            committed: true,
            proposed_points: 5,
          }),
          'SCRUM-2': round({
            ticket_key: 'SCRUM-2',
            closed: true,
            committed: true,
            proposed_points: 8,
          }),
        },
      }),
      ['boss', 'dev'],
      null
    )
    expect(md).toContain('# Planning poker recap — abc')
    expect(md).toContain('| SCRUM-1 | SCRUM-1 summary | **5** |')
    expect(md).toContain('**13 story points committed** across 2 tickets')
    expect(md).toContain('Scrum Master: boss')
    expect(md).toContain('boss, dev')
  })

  it('pre-set tickets and notes get their own sections', () => {
    const md = wrapUpMarkdown(
      'abc',
      state({
        tickets: [ticket('SCRUM-7', 3)],
        rounds: {
          'SCRUM-1': round({
            ticket_key: 'SCRUM-1',
            closed: true,
            discussion_notes: ['split the ticket, it mixes two concerns'],
          }),
        },
      }),
      ['boss'],
      'proud of this team'
    )
    expect(md).toContain('### Already estimated — skipped the deck')
    expect(md).toContain('- SCRUM-7 — SCRUM-7 summary — 3 SP')
    expect(md).toContain('## Discussion notes')
    expect(md).toContain('- **SCRUM-1** — split the ticket')
    expect(md).toContain('> proud of this team')
  })

  it('a Jira url makes the key a markdown link; no url → plain key', () => {
    const md = wrapUpMarkdown(
      'abc',
      state({
        tickets: [
          { ...ticket('SCRUM-1'), url: 'https://jira/browse/SCRUM-1' },
          ticket('SCRUM-2'),
        ],
        rounds: {
          'SCRUM-1': round({
            ticket_key: 'SCRUM-1',
            closed: true,
            committed: true,
            proposed_points: 5,
          }),
          'SCRUM-2': round({
            ticket_key: 'SCRUM-2',
            closed: true,
            committed: true,
            proposed_points: 3,
          }),
        },
      }),
      [],
      null
    )
    expect(md).toContain('[SCRUM-1](https://jira/browse/SCRUM-1)')
    expect(md).toContain('| SCRUM-2 |')
  })

  it('escapes pipes in summaries so the table never breaks', () => {
    const md = wrapUpMarkdown(
      'abc',
      state({
        tickets: [{ ...ticket('K-1'), summary: 'a | b' }],
        rounds: {
          'K-1': round({
            ticket_key: 'K-1',
            closed: true,
            committed: true,
            proposed_points: 2,
          }),
        },
      }),
      [],
      null
    )
    expect(md).toContain('| K-1 | a \\| b | **2** |')
  })

  it('a round on a removed ticket still rows on its key alone', () => {
    const md = wrapUpMarkdown(
      'abc',
      state({
        rounds: {
          GONE: round({
            ticket_key: 'GONE',
            closed: true,
            committed: true,
            proposed_points: 5,
          }),
        },
      }),
      [],
      null
    )
    expect(md).toContain('| GONE | — | **5** |')
  })

  it('vote spreads surface as Highlights superlatives', () => {
    const md = wrapUpMarkdown(
      'abc',
      state({
        rounds: {
          'K-1': round({
            ticket_key: 'K-1',
            closed: true,
            committed: true,
            proposed_points: 5,
            votes: { dev: 8, sam: 3 },
          }),
        },
      }),
      [],
      null
    )
    expect(md).toContain('## Highlights')
    expect(md).toContain('Most optimistic: **dev**')
    expect(md).toContain('The skeptic: **sam**')
  })

  it('empty session → header, team line, no estimate sections', () => {
    const md = wrapUpMarkdown('abc', state(), ['boss'], null)
    expect(md).toContain('# Planning poker recap — abc')
    expect(md).toContain('## Team (1)')
    expect(md).not.toContain('## Estimates')
    expect(md).not.toContain('## Discussion notes')
  })
})
