// Edge suite — lib/session.ts: the pure derivations every panel
// shares. Session-id parsing must accept the two shapes users paste
// (raw id, invite link) and reject the rest; stats must never
// double-count a committed round on an already-estimated ticket.
import { describe, expect, it } from 'vitest'
import {
  commentDraftKey,
  parseSessionId,
  sessionStats,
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
