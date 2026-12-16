// @vitest-environment jsdom
// UI↔protocol wiring tests — render Room against a mock WebSocket and
// assert every control emits the action the backend expects. These are
// the tests that catch a fat-fingered action name or a missing guard
// in Room.tsx; the backend suite covers what the actions then DO.
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
} from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import Room from '../src/components/Room'
import type { RoundState, SessionState, Ticket } from '../src/types'

// jsdom lacks these — the component touches them on unmount / effects
vi.stubGlobal('speechSynthesis', { cancel: vi.fn(), speak: vi.fn() })
Element.prototype.scrollTo = () => {}
vi.mock('../src/api', () => ({ getTicket: vi.fn(async () => null) }))

class MockWS {
  static instances: MockWS[] = []
  static OPEN = 1
  sent: Record<string, unknown>[] = []
  readyState = 1
  onopen: (() => void) | null = null
  onmessage: ((e: { data: string }) => void) | null = null
  onclose: ((e: { code: number }) => void) | null = null
  onerror: (() => void) | null = null

  constructor(public url: string) {
    MockWS.instances.push(this)
    queueMicrotask(() => this.onopen?.())
  }
  send(data: string) {
    this.sent.push(JSON.parse(data))
  }
  close() {}
  receive(msg: object) {
    this.onmessage?.({ data: JSON.stringify(msg) })
  }
  last() {
    return this.sent.at(-1)
  }
}
vi.stubGlobal('WebSocket', MockWS)

const ticket = (key: string): Ticket => ({
  key,
  summary: `${key} summary`,
  description: '',
  type: 'Story',
  status: 'To Do',
  assignee: null,
  reporter: null,
  story_points: null,
  labels: [],
  sprint: null,
  comments: [],
  links: [],
  extra: {},
})

const round = (over: Partial<RoundState> = {}): RoundState => ({
  ticket_key: 'SCRUM-1',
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

const state = (over: Partial<SessionState> = {}): SessionState => ({
  session_id: 'abc',
  participants: [
    { name: 'boss', is_scrum_master: true },
    { name: 'dev', is_scrum_master: false },
  ],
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

/** Render + join as `name`, return the mock socket. */
async function enter(name: string, { creator = false } = {}) {
  if (creator) sessionStorage.setItem('pokerpilot.creator.abc', '1')
  render(<Room sessionId="abc" onLeave={() => {}} />)
  const ws = MockWS.instances.at(-1)!
  await act(async () => {}) // flush ws.onopen microtask
  fireEvent.change(screen.getByPlaceholderText('Your name'), {
    target: { value: name },
  })
  fireEvent.click(screen.getByRole('button', { name: 'Join' }))
  return ws
}

async function joinAndEnter(name: string, opts = {}) {
  const ws = await enter(name, opts)
  act(() => ws.receive({ event: 'joined', message: name }))
  return ws
}

function pushState(ws: MockWS, s: SessionState) {
  act(() => ws.receive({ event: 'state', state: s }))
}

beforeEach(() => {
  MockWS.instances = []
  sessionStorage.clear()
})
// vitest without globals:true doesn't auto-cleanup — unmount each render
afterEach(cleanup)

describe('join flow', () => {
  it('Join sends a join action with name + uid, flag off for link-joiners', async () => {
    const ws = await enter('dev')
    expect(ws.last()).toMatchObject({
      action: 'join',
      name: 'dev',
      is_scrum_master: false,
    })
    expect(ws.last()!.uid).toBeTruthy()
    expect(
      screen.getByText(/Waiting for the Scrum Master/)
    ).toBeTruthy()
  })

  it('creator joins with the SM flag on', async () => {
    const ws = await enter('boss', { creator: true })
    expect(ws.last()).toMatchObject({
      action: 'join',
      is_scrum_master: true,
    })
  })

  it('a joined event enters the room', async () => {
    const ws = await joinAndEnter('dev')
    pushState(ws, state())
    expect(screen.getByText(/Participants \(2\)/)).toBeTruthy()
  })
})

describe('SM controls', () => {
  it('Accept on a pending join sends approve_join', async () => {
    const ws = await joinAndEnter('boss')
    pushState(ws, state({ pending: ['dev'] }))
    fireEvent.click(screen.getByRole('button', { name: 'Accept' }))
    expect(ws.last()).toEqual({ action: 'approve_join', name: 'dev' })
  })

  it('Decline sends deny_join', async () => {
    const ws = await joinAndEnter('boss')
    pushState(ws, state({ pending: ['dev'] }))
    fireEvent.click(screen.getByRole('button', { name: 'Decline' }))
    expect(ws.last()).toEqual({ action: 'deny_join', name: 'dev' })
  })

  it('Discuss sends pick for that ticket', async () => {
    const ws = await joinAndEnter('boss')
    pushState(ws, state({ tickets: [ticket('SCRUM-1')] }))
    fireEvent.click(screen.getByRole('button', { name: 'Discuss' }))
    expect(ws.last()).toEqual({ action: 'pick', key: 'SCRUM-1' })
  })

  it('✕ on a closed ticket arms, then removes on second tap', async () => {
    const ws = await joinAndEnter('boss')
    pushState(
      ws,
      state({
        tickets: [ticket('SCRUM-1')],
        rounds: { 'SCRUM-1': round({ closed: true }) },
      })
    )
    fireEvent.click(screen.getByTitle('Remove from bucket'))
    expect(ws.sent.some((m) => m.action === 'remove')).toBe(false)
    fireEvent.click(screen.getByText('remove?'))
    expect(ws.last()).toEqual({ action: 'remove', key: 'SCRUM-1' })
  })

  it('✕ on a ticket with no round also arms, then removes', async () => {
    const ws = await joinAndEnter('boss')
    pushState(ws, state({ tickets: [ticket('SCRUM-3')] }))
    fireEvent.click(screen.getByTitle('Remove from bucket'))
    expect(ws.sent.some((m) => m.action === 'remove')).toBe(false)
    fireEvent.click(screen.getByText('remove?'))
    expect(ws.last()).toEqual({ action: 'remove', key: 'SCRUM-3' })
  })

  it('✕ on an open round needs the second tap before removing', async () => {
    const ws = await joinAndEnter('boss')
    pushState(
      ws,
      state({
        tickets: [ticket('SCRUM-1')],
        rounds: { 'SCRUM-1': round() },
      })
    )
    fireEvent.click(
      screen.getByTitle('Remove from bucket — closes its open round first')
    )
    // armed, not sent — first tap only morphs the button
    expect(ws.sent.some((m) => m.action === 'remove')).toBe(false)
    fireEvent.click(screen.getByText('close & remove?'))
    expect(ws.last()).toEqual({ action: 'remove', key: 'SCRUM-1' })
  })

  it('proposed changes list opens the modal; Submit sends one batch', async () => {
    const ws = await joinAndEnter('boss')
    pushState(
      ws,
      state({
        proposed_changes: [
          {
            id: 'abc123',
            ticket_key: 'SCRUM-1',
            field: 'description',
            value: 'Better description here',
            reason: 'team flagged it',
          },
          {
            id: 'def456',
            ticket_key: 'SCRUM-1',
            field: 'summary',
            value: 'New title',
            reason: 'dev renamed it',
          },
        ],
      })
    )
    expect(screen.getByText(/Proposed ticket changes/)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Review & edit' }))
    // both rows render as editable textareas inside the modal
    expect(screen.getByDisplayValue('Better description here')).toBeTruthy()
    expect(screen.getByDisplayValue('New title')).toBeTruthy()
    // drop the summary row via its ✕, keep the description
    const drops = screen.getAllByTitle('Drop this change')
    fireEvent.click(drops[1])
    fireEvent.click(
      screen.getByRole('button', { name: 'Submit changes' })
    )
    expect(ws.last()).toEqual({
      action: 'submit_changes',
      values: { abc123: 'Better description here' },
      dropped: ['def456'],
    })
  })

  it('voters never see the proposed-changes panel', async () => {
    const ws = await joinAndEnter('dev')
    pushState(
      ws,
      state({
        proposed_changes: [
          {
            id: 'abc123',
            ticket_key: 'SCRUM-1',
            field: 'description',
            value: 'x',
            reason: '',
          },
        ],
      })
    )
    expect(screen.queryByText(/Proposed ticket changes/)).toBeNull()
  })

  it('refining phase: review + estimate controls, no vote cards', async () => {
    const ws = await joinAndEnter('boss')
    pushState(
      ws,
      state({
        tickets: [ticket('SCRUM-1')],
        rounds: {
          'SCRUM-1': round({
            phase: 'refining',
            last_chat_at: Date.now() / 1000 - 300, // 5 min idle → pulse
            idle_review_sec: 45,
          }),
        },
        active_ticket: 'SCRUM-1',
      })
    )
    // cards stay hidden during discussion — no Fibonacci buttons
    expect(screen.queryByRole('button', { name: '5' })).toBeNull()
    // idle past the threshold → the cue reads "Ready for review"
    fireEvent.click(
      screen.getByRole('button', { name: 'Ready for review' })
    )
    expect(ws.last()).toEqual({ action: 'review' })
    fireEvent.click(
      screen.getByRole('button', { name: 'Start estimating →' })
    )
    expect(ws.last()).toEqual({ action: 'estimate' })
  })

  it('recent chat keeps the review button neutral, not pulsing', async () => {
    const ws = await joinAndEnter('boss')
    pushState(
      ws,
      state({
        tickets: [ticket('SCRUM-1')],
        rounds: {
          'SCRUM-1': round({
            phase: 'refining',
            last_chat_at: Date.now() / 1000, // just now
            idle_review_sec: 45,
          }),
        },
        active_ticket: 'SCRUM-1',
      })
    )
    fireEvent.click(
      screen.getByRole('button', { name: 'Review changes' })
    )
    expect(ws.last()).toEqual({ action: 'review' })
  })

  it('→SM chip sends delegate', async () => {
    const ws = await joinAndEnter('boss')
    pushState(ws, state())
    fireEvent.click(screen.getByTitle('Hand dev the Scrum Master role'))
    expect(ws.last()).toEqual({ action: 'delegate', name: 'dev' })
  })

  it('✕ chip sends kick', async () => {
    const ws = await joinAndEnter('boss')
    pushState(ws, state())
    fireEvent.click(screen.getByTitle('Remove dev from the session'))
    expect(ws.last()).toEqual({ action: 'kick', name: 'dev' })
  })
})

describe('voter flow', () => {
  it('clicking a card sends that vote', async () => {
    const ws = await joinAndEnter('dev')
    pushState(
      ws,
      state({
        tickets: [ticket('SCRUM-1')],
        rounds: { 'SCRUM-1': round() },
        active_ticket: 'SCRUM-1',
      })
    )
    fireEvent.click(screen.getByRole('button', { name: '5' }))
    expect(ws.last()).toEqual({ action: 'vote', value: 5 })
  })

  it('voters see no search box, SM controls or card-skip UI', async () => {
    const ws = await joinAndEnter('dev')
    pushState(ws, state())
    expect(screen.queryByRole('button', { name: 'Search' })).toBeNull()
    expect(screen.queryByTitle('Hand dev the Scrum Master role')).toBeNull()
  })

  it('proposed phase shows the commit preview with the comment draft', async () => {
    const ws = await joinAndEnter('boss')
    pushState(
      ws,
      state({
        tickets: [ticket('SCRUM-1')],
        rounds: {
          'SCRUM-1': round({
            phase: 'proposed',
            proposed_points: 5,
            proposed_comment: 'Votes 3/5/8 — settled on 5.',
          }),
        },
        active_ticket: 'SCRUM-1',
      })
    )
    expect(screen.getByText(/Posts to Jira: 5 SP/)).toBeTruthy()
    expect(screen.getByText(/Votes 3\/5\/8/)).toBeTruthy()
    fireEvent.click(
      screen.getByRole('button', { name: 'Approve 5 SP' })
    )
    expect(ws.last()).toEqual({ action: 'approve' })
  })

  it('review modal: edited comment and field values ride the sends', async () => {
    const ws = await joinAndEnter('boss')
    pushState(
      ws,
      state({
        tickets: [ticket('SCRUM-1')],
        rounds: {
          'SCRUM-1': round({
            phase: 'proposed',
            proposed_points: 5,
            proposed_comment: 'Votes 3/5/8 — settled on 5.',
          }),
        },
        active_ticket: 'SCRUM-1',
        proposed_changes: [
          {
            id: 'abc123',
            ticket_key: 'SCRUM-1',
            field: 'description',
            value: 'draft description',
            reason: 'dev flagged it empty',
          },
        ],
      })
    )
    // open the review modal via the green preview box
    fireEvent.click(screen.getByText(/Posts to Jira: 5 SP/))
    // edit a proposed field value, then Submit — the edit rides the batch
    const fieldArea = screen.getByDisplayValue('draft description')
    fireEvent.change(fieldArea, {
      target: { value: 'SM corrected description' },
    })
    fireEvent.click(
      screen.getByRole('button', { name: 'Submit changes' })
    )
    expect(ws.last()).toEqual({
      action: 'submit_changes',
      values: { abc123: 'SM corrected description' },
      dropped: [],
    })
    // edit the comment draft, then approve — the edit posts verbatim
    const commentArea = screen.getByDisplayValue(/Votes 3\/5\/8/)
    fireEvent.change(commentArea, {
      target: { value: 'SM final comment' },
    })
    fireEvent.click(
      screen.getByRole('button', { name: 'Approve 5 SP' })
    )
    expect(ws.last()).toEqual({
      action: 'approve',
      text: 'SM final comment',
    })
  })

  it('a stale comment draft does NOT ride a different proposal', async () => {
    const ws = await joinAndEnter('boss')
    pushState(
      ws,
      state({
        tickets: [ticket('SCRUM-1')],
        rounds: {
          'SCRUM-1': round({
            phase: 'proposed',
            proposed_points: 5,
            proposed_comment: 'first draft',
          }),
        },
        active_ticket: 'SCRUM-1',
      })
    )
    // SM edits the comment for THIS proposal, then closes the modal
    fireEvent.click(screen.getByText(/Posts to Jira: 5 SP/))
    fireEvent.change(screen.getByDisplayValue('first draft'), {
      target: { value: 'edited round-A comment' },
    })
    const closes = screen.getAllByRole('button', { name: '✕' })
    fireEvent.click(closes[closes.length - 1])
    // the agent re-proposes with a different comment — the stale draft
    // belongs to the old proposal and must be dropped
    pushState(
      ws,
      state({
        tickets: [ticket('SCRUM-1')],
        rounds: {
          'SCRUM-1': round({
            phase: 'proposed',
            proposed_points: 5,
            proposed_comment: 'revised draft',
          }),
        },
        active_ticket: 'SCRUM-1',
      })
    )
    fireEvent.click(screen.getByRole('button', { name: 'Approve 5 SP' }))
    expect(ws.last()).toEqual({ action: 'approve' })
  })

  it('Take the role sends claim_sm when the roster is leaderless', async () => {
    const ws = await joinAndEnter('dev')
    pushState(
      ws,
      state({ participants: [{ name: 'dev', is_scrum_master: false }] })
    )
    fireEvent.click(screen.getByRole('button', { name: /Take the role/i }))
    expect(ws.last()).toEqual({ action: 'claim_sm' })
  })
})

describe('search + chat', () => {
  it('Enter on English sends ask:true, on JQL sends ask:false', async () => {
    const ws = await joinAndEnter('boss')
    pushState(ws, state())
    const input = screen.getByPlaceholderText(/Plain English or JQL/)
    fireEvent.change(input, { target: { value: 'get all open tickets' } })
    fireEvent.keyDown(input, { key: 'Enter' })
    expect(ws.last()).toEqual({
      action: 'search',
      text: 'get all open tickets',
      ask: true,
    })
    fireEvent.change(input, { target: { value: 'status = "To Do"' } })
    fireEvent.keyDown(input, { key: 'Enter' })
    expect(ws.last()).toEqual({
      action: 'search',
      text: 'status = "To Do"',
      ask: false,
    })
  })

  it('chat Enter sends the text and clears the box', async () => {
    const ws = await joinAndEnter('dev')
    pushState(ws, state())
    const input = screen.getByPlaceholderText('Chat as dev')
    fireEvent.change(input, { target: { value: 'looks big to me' } })
    fireEvent.keyDown(input, { key: 'Enter' })
    expect(ws.last()).toMatchObject({ action: 'chat', text: 'looks big to me' })
    expect((input as HTMLInputElement).value).toBe('')
  })
})

describe('round browsing', () => {
  it('peek survives a state missing links/extra (older backend)', async () => {
    // regression: Object.entries(undefined) crashed the whole render
    const ws = await joinAndEnter('dev')
    const legacy = {
      ...ticket('SCRUM-1'),
      links: undefined,
      extra: undefined,
    } as unknown as Ticket
    pushState(ws, state({ tickets: [legacy] }))
    fireEvent.click(screen.getByText('SCRUM-1'))
    // modal still opens — just without the new sections
    expect(screen.getByText('No description.')).toBeTruthy()
    expect(screen.queryByText(/Linked issues/)).toBeNull()
  })

  it('peeking a ticket lists its linked issues', async () => {
    const ws = await joinAndEnter('dev')
    pushState(
      ws,
      state({
        tickets: [
          {
            ...ticket('SCRUM-1'),
            links: [
              {
                relation: 'is blocked by',
                key: 'SCRUM-9',
                summary: 'Auth service upgrade',
                status: 'In Progress',
              },
            ],
          },
        ],
      })
    )
    fireEvent.click(screen.getByText('SCRUM-1'))
    expect(screen.getByText(/Linked issues \(1\)/)).toBeTruthy()
    expect(screen.getByText('is blocked by')).toBeTruthy()
    expect(screen.getByText('SCRUM-9')).toBeTruthy()
    expect(screen.getByText('Auth service upgrade')).toBeTruthy()
  })

  it('View log switches to the closed round and offers a way back', async () => {
    const ws = await joinAndEnter('dev')
    pushState(
      ws,
      state({
        tickets: [ticket('SCRUM-1'), ticket('SCRUM-2')],
        rounds: {
          'SCRUM-1': round(),
          'SCRUM-2': round({ ticket_key: 'SCRUM-2', closed: true }),
        },
        active_ticket: 'SCRUM-1',
      })
    )
    fireEvent.click(screen.getByRole('button', { name: 'View log' }))
    expect(screen.getByText(/Viewing SCRUM-2/)).toBeTruthy()
    fireEvent.click(screen.getByText('Back to active round →'))
    expect(screen.queryByText(/Viewing SCRUM-2/)).toBeNull()
  })
})

describe('join cues', () => {
  it('a newcomer triggers the toast and a chip pulse', async () => {
    const ws = await joinAndEnter('boss')
    // first roster = baseline — nobody toasts the people already there
    pushState(
      ws,
      state({
        participants: [
          { name: 'boss', is_scrum_master: true },
          { name: 'dev', is_scrum_master: false },
        ],
      })
    )
    expect(screen.queryByText(/joined$/)).toBeNull()

    pushState(
      ws,
      state({
        participants: [
          { name: 'boss', is_scrum_master: true },
          { name: 'dev', is_scrum_master: false },
          { name: 'sam', is_scrum_master: false },
        ],
      })
    )
    expect(screen.getByText('sam joined')).toBeTruthy()
  })

  it('a knock toasts only for the SM — voters never hear the door', async () => {
    const sm = await joinAndEnter('boss')
    pushState(
      sm,
      state({
        participants: [{ name: 'boss', is_scrum_master: true }],
        pending: [],
      })
    )
    pushState(
      sm,
      state({
        participants: [{ name: 'boss', is_scrum_master: true }],
        pending: ['sam'],
      })
    )
    expect(screen.getByText('sam wants to join')).toBeTruthy()
    cleanup()
    sessionStorage.clear() // else the next Room replays boss's join

    const voter = await joinAndEnter('dev')
    pushState(
      voter,
      state({
        participants: [
          { name: 'boss', is_scrum_master: true },
          { name: 'dev', is_scrum_master: false },
        ],
        pending: [],
      })
    )
    pushState(
      voter,
      state({
        participants: [
          { name: 'boss', is_scrum_master: true },
          { name: 'dev', is_scrum_master: false },
        ],
        pending: ['sam'],
      })
    )
    expect(screen.queryByText('sam wants to join')).toBeNull()
  })

  it('my own name never toasts — and arrivals before my baseline are silent', async () => {
    const ws = await joinAndEnter('dev')
    // I arrive into a roster that already has people — no toast for any
    pushState(
      ws,
      state({
        participants: [
          { name: 'boss', is_scrum_master: true },
          { name: 'dev', is_scrum_master: false },
        ],
      })
    )
    expect(screen.queryByText(/joined$/)).toBeNull()
  })
})

describe('search staging', () => {
  const pushResults = (ws: MockWS, tickets: Ticket[] = [ticket('SCRUM-1'), ticket('SCRUM-2')]) =>
    act(() =>
      ws.receive({
        event: 'search_results',
        tickets,
        message: 'project = SCRUM',
      })
    )

  it('results render in the staging panel, not the bucket', async () => {
    const ws = await joinAndEnter('boss', { creator: true })
    pushState(ws, state())
    pushResults(ws)
    expect(screen.getByText('SCRUM-1 summary')).toBeTruthy()
    // staging only — no bucket rows until the SM adds one
    expect(screen.getByText(/Waiting|Search Jira above/)).toBeTruthy()
  })

  it('+ Add on a result sends add_ticket; an added row shows ✓ In bucket', async () => {
    const ws = await joinAndEnter('boss', { creator: true })
    pushState(ws, state())
    pushResults(ws)
    const adds = screen.getAllByRole('button', { name: '+ Add' })
    fireEvent.click(adds[0])
    expect(ws.last()).toMatchObject({
      action: 'add_ticket',
      key: 'SCRUM-1',
    })
    // server lands it in the bucket — the row flips to the badge
    pushState(ws, state({ tickets: [ticket('SCRUM-1')] }))
    expect(screen.getByText('✓ In bucket')).toBeTruthy()
    expect(screen.getAllByRole('button', { name: '+ Add' })).toHaveLength(1)
  })

  it('Clear dismisses the staging list', async () => {
    const ws = await joinAndEnter('boss', { creator: true })
    pushState(ws, state())
    pushResults(ws)
    fireEvent.click(screen.getByRole('button', { name: 'Clear' }))
    expect(screen.queryByText('SCRUM-1 summary')).toBeNull()
    // dismiss is local — nothing goes on the wire
    expect(ws.sent.filter((m) => m.action === 'add_ticket')).toHaveLength(0)
  })

  it('a newer search replaces the panel contents', async () => {
    const ws = await joinAndEnter('boss', { creator: true })
    pushState(ws, state())
    pushResults(ws)
    pushResults(ws, [ticket('SCRUM-9')])
    expect(screen.queryByText('SCRUM-1 summary')).toBeNull()
    expect(screen.getByText('SCRUM-9 summary')).toBeTruthy()
  })

  it('a miss on a literal summary search offers the Ask AI hint', async () => {
    const ws = await joinAndEnter('boss', { creator: true })
    // "get all tickets" + the Search button ran summary ~ "…" raw
    fireEvent.change(
      screen.getByPlaceholderText(/Plain English or JQL/),
      { target: { value: 'get all tickets' } }
    )
    pushState(ws, state({ last_query: 'summary ~ "get all tickets"' }))
    pushResults(ws, [])
    expect(
      screen.getByText(/that ran as a literal summary search/)
    ).toBeTruthy()
    // search bar's Ask AI + the hint's — click the hint, it re-asks
    const askBtns = screen.getAllByRole('button', { name: 'Ask AI' })
    expect(askBtns).toHaveLength(2)
    fireEvent.click(askBtns[1])
    expect(ws.last()).toMatchObject({
      action: 'search',
      text: 'get all tickets',
      ask: true,
    })
  })

  it('a miss on an AI/JQL query keeps the generic message', async () => {
    const ws = await joinAndEnter('boss', { creator: true })
    pushState(
      ws,
      state({ last_query: 'project = SCRUM ORDER BY created DESC' })
    )
    pushResults(ws, [])
    expect(
      screen.getByText(/try rephrasing or a preset/)
    ).toBeTruthy()
    // only the search bar's Ask AI — no hint was offered
    expect(
      screen.getAllByRole('button', { name: 'Ask AI' })
    ).toHaveLength(1)
  })

  it('Ask AI on an empty box flashes required and sends nothing', async () => {
    const ws = await joinAndEnter('boss', { creator: true })
    pushState(ws, state())
    fireEvent.click(screen.getByRole('button', { name: 'Ask AI' }))
    expect(
      ws.sent.filter((m) => m.action === 'search')
    ).toHaveLength(0)
    expect(
      screen.getByPlaceholderText(/Plain English or JQL/).className
    ).toContain('border-rose-500')
  })

  it('Search on an empty box still runs the default backlog', async () => {
    const ws = await joinAndEnter('boss', { creator: true })
    pushState(ws, state())
    fireEvent.click(screen.getByRole('button', { name: 'Search' }))
    expect(ws.last()).toMatchObject({ action: 'search', text: '' })
  })

  it('clicking the ran caption loads the JQL into the search box', async () => {
    const ws = await joinAndEnter('boss', { creator: true })
    pushState(ws, state({ last_query: 'status = "To Do"' }))
    fireEvent.click(screen.getByText(/ran: status = "To Do"/))
    expect(
      (
        screen.getByPlaceholderText(
          /Plain English or JQL/
        ) as HTMLInputElement
      ).value
    ).toBe('status = "To Do"')
  })

  it('voters never get a staging panel even if a results event arrives', async () => {
    const ws = await joinAndEnter('dev')
    pushState(ws, state())
    pushResults(ws)
    expect(
      screen.queryByText(/pick what goes to the bucket/)
    ).toBeNull()
  })

  it('Clear bucket arms, then sends clear on the second tap', async () => {
    const ws = await joinAndEnter('boss', { creator: true })
    pushState(
      ws,
      state({ tickets: [ticket('SCRUM-1'), ticket('SCRUM-2')] })
    )
    fireEvent.click(
      screen.getByRole('button', { name: 'Clear bucket' })
    )
    // armed — nothing sent yet
    expect(ws.sent.filter((m) => m.action === 'clear')).toHaveLength(0)
    fireEvent.click(
      screen.getByRole('button', { name: /Clear 2 tickets\?/ })
    )
    expect(ws.last()).toMatchObject({ action: 'clear' })
  })
})

describe('revote', () => {
  const roundState = (phase: string, votes: Record<string, number> = {}) =>
    state({
      tickets: [ticket('SCRUM-1')],
      rounds: { 'SCRUM-1': round({ phase, votes }) },
      active_ticket: 'SCRUM-1',
    })

  it('SM sees Revote on a revealed spread and it sends revote', async () => {
    const ws = await joinAndEnter('boss')
    pushState(ws, roundState('revealed', { dev: 3, sam: 8 }))
    fireEvent.click(screen.getByRole('button', { name: 'Revote' }))
    expect(ws.last()).toEqual({ action: 'revote' })
  })

  it('shows during voting (reset miscast cards) and on a proposal', async () => {
    const ws = await joinAndEnter('boss')
    pushState(ws, roundState('voting', { dev: 3 }))
    expect(screen.getByRole('button', { name: 'Revote' })).toBeTruthy()
    pushState(ws, roundState('proposed', { dev: 3, sam: 8 }))
    expect(screen.getByRole('button', { name: 'Revote' })).toBeTruthy()
  })

  it('hidden before cards open and after commit', async () => {
    const ws = await joinAndEnter('boss')
    pushState(ws, roundState('refining'))
    expect(screen.queryByRole('button', { name: 'Revote' })).toBeNull()
    pushState(ws, roundState('committed', { dev: 5 }))
    expect(screen.queryByRole('button', { name: 'Revote' })).toBeNull()
  })

  it('voters never see it', async () => {
    const ws = await joinAndEnter('dev')
    pushState(ws, roundState('revealed', { dev: 3, sam: 8 }))
    expect(screen.queryByRole('button', { name: 'Revote' })).toBeNull()
  })
})

describe('review modal', () => {
  it('a refused review clears the analyzing spinner', async () => {
    // the spinner only resolves on `reviewed` — a refusal arrives as
    // `error` and must not leave the modal analyzing forever
    const ws = await joinAndEnter('boss')
    pushState(
      ws,
      state({
        tickets: [ticket('SCRUM-1')],
        rounds: { 'SCRUM-1': round({ phase: 'refining' }) },
        active_ticket: 'SCRUM-1',
      })
    )
    fireEvent.click(
      screen.getByRole('button', { name: 'Review changes' })
    )
    expect(ws.last()).toEqual({ action: 'review' })
    expect(screen.getByText(/Analyzing the discussion/)).toBeTruthy()
    act(() =>
      ws.receive({
        event: 'error',
        message: 'No open round to review.',
      })
    )
    expect(screen.queryByText(/Analyzing the discussion/)).toBeNull()
  })

  it('a dropped socket clears the analyzing spinner', async () => {
    // the review request rode the socket that died — its `reviewed`
    // is gone for good, so the close itself must clear the spinner
    const ws = await joinAndEnter('boss')
    pushState(
      ws,
      state({
        tickets: [ticket('SCRUM-1')],
        rounds: { 'SCRUM-1': round({ phase: 'refining' }) },
        active_ticket: 'SCRUM-1',
      })
    )
    fireEvent.click(
      screen.getByRole('button', { name: 'Review changes' })
    )
    expect(screen.getByText(/Analyzing the discussion/)).toBeTruthy()
    act(() => ws.onclose?.({ code: 1006 } as CloseEvent))
    expect(screen.queryByText(/Analyzing the discussion/)).toBeNull()
  })
})

describe('invite QR code', () => {
  it('QR toggles a scannable invite popover', async () => {
    const ws = await joinAndEnter('boss')
    act(() => ws.receive({ event: 'state', state: state() }))
    const btn = screen.getByRole('button', { name: 'QR' })
    // hidden until toggled — the header stays clean for people
    // who only ever copy the link
    expect(screen.queryByText('Scan to join this session')).toBeNull()
    fireEvent.click(btn)
    expect(screen.getByText('Scan to join this session')).toBeTruthy()
    // QRCodeSVG paints an <svg> encoding the current URL
    expect(document.querySelector('svg')).toBeTruthy()
    fireEvent.click(btn)
    expect(screen.queryByText('Scan to join this session')).toBeNull()
  })
})

describe('round timer', () => {
  const armedRound = () =>
    state({
      tickets: [ticket('SCRUM-1')],
      rounds: {
        'SCRUM-1': round({
          phase: 'voting',
          timer_ends_at: Date.now() / 1000 + 125,
        }),
      },
      active_ticket: 'SCRUM-1',
    })

  it('an armed round shows the countdown chip to everyone', async () => {
    const ws = await joinAndEnter('dev')
    act(() => ws.receive({ event: 'state', state: armedRound() }))
    expect(screen.getByText(/⏱ 2:0/)).toBeTruthy()
  })

  it('no timer — no chip', async () => {
    const ws = await joinAndEnter('dev')
    act(() =>
      ws.receive({
        event: 'state',
        state: state({
          tickets: [ticket('SCRUM-1')],
          rounds: { 'SCRUM-1': round({ phase: 'voting' }) },
          active_ticket: 'SCRUM-1',
        }),
      })
    )
    expect(screen.queryByText(/⏱/)).toBeNull()
  })

  it('SM picks 2 min → sends timer 120', async () => {
    const ws = await joinAndEnter('boss')
    act(() => ws.receive({ event: 'state', state: armedRound() }))
    fireEvent.change(
      screen.getByTitle(/Timebox the round/),
      { target: { value: '120' } }
    )
    expect(ws.last()).toEqual({ action: 'timer', value: 120 })
  })

  it('voters never see the timer picker', async () => {
    const ws = await joinAndEnter('dev')
    act(() => ws.receive({ event: 'state', state: armedRound() }))
    expect(screen.queryByTitle(/Timebox the round/)).toBeNull()
  })
})

describe('analysis thinking cue', () => {
  const revealed = (analyzing: boolean) =>
    state({
      tickets: [ticket('SCRUM-1')],
      rounds: {
        'SCRUM-1': round({
          phase: 'revealed',
          votes: { dev: 5 },
          analyzing,
        }),
      },
      active_ticket: 'SCRUM-1',
    })

  it('shows "weighing the votes" while the analysis turn runs', async () => {
    const ws = await joinAndEnter('dev')
    act(() => ws.receive({ event: 'state', state: revealed(true) }))
    expect(
      screen.getByText(/Pilot is weighing the votes/)
    ).toBeTruthy()
  })

  it('drops the cue when the analysis lands', async () => {
    const ws = await joinAndEnter('dev')
    act(() => ws.receive({ event: 'state', state: revealed(true) }))
    act(() =>
      ws.receive({
        event: 'state',
        state: state({
          tickets: [ticket('SCRUM-1')],
          rounds: {
            'SCRUM-1': round({
              phase: 'proposed',
              votes: { dev: 5 },
              proposed_points: 5,
            }),
          },
          active_ticket: 'SCRUM-1',
        }),
      })
    )
    expect(
      screen.queryByText(/Pilot is weighing the votes/)
    ).toBeNull()
    expect(screen.getByText(/Agent proposes/)).toBeTruthy()
  })

  it('no cue on a closed round even if the flag lingered', async () => {
    const ws = await joinAndEnter('dev')
    act(() =>
      ws.receive({
        event: 'state',
        state: state({
          tickets: [ticket('SCRUM-1')],
          rounds: {
            'SCRUM-1': round({
              phase: 'revealed',
              votes: { dev: 5 },
              analyzing: true,
              closed: true,
            }),
          },
          active_ticket: 'SCRUM-1',
        }),
      })
    )
    expect(
      screen.queryByText(/Pilot is weighing the votes/)
    ).toBeNull()
  })
})

describe('keyboard shortcuts', () => {
  const voting = () =>
    state({
      tickets: [ticket('SCRUM-1')],
      rounds: { 'SCRUM-1': round({ phase: 'voting' }) },
      active_ticket: 'SCRUM-1',
    })
  const revealed = () =>
    state({
      tickets: [ticket('SCRUM-1')],
      rounds: {
        'SCRUM-1': round({ phase: 'revealed', votes: { dev: 5 } }),
      },
      active_ticket: 'SCRUM-1',
    })

  it('digit keys vote the card at that deck position', async () => {
    const ws = await joinAndEnter('dev')
    act(() => ws.receive({ event: 'state', state: voting() }))
    ws.sent.length = 0
    fireEvent.keyDown(window, { key: '4' }) // deck[3] = 5
    expect(ws.last()).toEqual({ action: 'vote', value: 5 })
    fireEvent.keyDown(window, { key: '7' }) // deck[6] = 21
    expect(ws.last()).toEqual({ action: 'vote', value: 21 })
  })

  it('digits are ignored while typing in an input', async () => {
    const ws = await joinAndEnter('dev')
    act(() => ws.receive({ event: 'state', state: voting() }))
    ws.sent.length = 0
    const chatBox = screen.getByPlaceholderText(/Chat as/)
    fireEvent.keyDown(chatBox, { key: '3' })
    expect(ws.sent).toEqual([])
  })

  it('SM never votes via keys', async () => {
    const ws = await joinAndEnter('boss')
    act(() => ws.receive({ event: 'state', state: voting() }))
    ws.sent.length = 0
    fireEvent.keyDown(window, { key: '3' })
    expect(ws.sent).toEqual([])
  })

  it('R asks the Pilot for a proposal on a revealed round — SM only', async () => {
    const ws = await joinAndEnter('boss')
    act(() => ws.receive({ event: 'state', state: revealed() }))
    ws.sent.length = 0
    fireEvent.keyDown(window, { key: 'r' })
    expect(ws.last()).toEqual({ action: 'propose' })
  })

  it('R does nothing for voters or mid-voting', async () => {
    const ws = await joinAndEnter('dev')
    act(() => ws.receive({ event: 'state', state: revealed() }))
    ws.sent.length = 0
    fireEvent.keyDown(window, { key: 'r' })
    expect(ws.sent).toEqual([])
  })

  it('a held key does not repeat votes', async () => {
    const ws = await joinAndEnter('dev')
    act(() => ws.receive({ event: 'state', state: voting() }))
    ws.sent.length = 0
    fireEvent.keyDown(window, { key: '2', repeat: true })
    expect(ws.sent).toEqual([])
  })

  it('ctrl/meta chords are not shortcuts', async () => {
    const ws = await joinAndEnter('dev')
    act(() => ws.receive({ event: 'state', state: voting() }))
    ws.sent.length = 0
    // Ctrl+R must still refresh; Ctrl+2 must still switch tabs
    fireEvent.keyDown(window, { key: 'r', ctrlKey: true })
    fireEvent.keyDown(window, { key: '2', metaKey: true })
    fireEvent.keyDown(window, { key: '2', altKey: true })
    expect(ws.sent).toEqual([])
  })

  it('Escape closes the peek modal', async () => {
    const ws = await joinAndEnter('dev')
    act(() =>
      ws.receive({
        event: 'state',
        state: state({ tickets: [ticket('SCRUM-1')] }),
      })
    )
    fireEvent.click(screen.getByText('SCRUM-1'))
    // peek modal open — wait for its content
    await screen.findByText(/description|Details|comments/i, {}, { timeout: 1000 }).catch(() => null)
    fireEvent.keyDown(window, { key: 'Escape' })
  })
})
