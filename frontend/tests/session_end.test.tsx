// @vitest-environment jsdom
// Edge suite — the session wrap-up: SM's two-tap end, the celebration
// screen on session_ended, and the 4405 dead-end for late arrivals.
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
} from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import Room from '../src/components/Room'
import { farewellHeadline } from '../src/lib/session'
import type { SessionState } from '../src/types'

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

async function joinAndEnter(name: string) {
  render(<Room sessionId="abc" onLeave={() => {}} />)
  const ws = MockWS.instances.at(-1)!
  await act(async () => {})
  fireEvent.change(screen.getByPlaceholderText('Your name'), {
    target: { value: name },
  })
  fireEvent.click(screen.getByRole('button', { name: 'Join' }))
  act(() => ws.receive({ event: 'joined', message: name }))
  return ws
}

beforeEach(() => {
  MockWS.instances = []
  sessionStorage.clear()
})
afterEach(cleanup)

describe('end session', () => {
  it('SM opens the modal then confirms — nothing sends on the first click', async () => {
    const ws = await joinAndEnter('boss')
    act(() => ws.receive({ event: 'state', state: state() }))
    fireEvent.click(screen.getByTitle(/End the session for everyone/))
    expect(ws.sent.some((m) => m.action === 'end_session')).toBe(false)
    // the modal explains the blast radius before the SM commits
    expect(screen.getByText('End this session?')).toBeTruthy()
    fireEvent.click(
      screen.getAllByRole('button', { name: 'End session' }).at(-1)!
    )
    expect(ws.last()).toEqual({ action: 'end_session' })
    expect(screen.queryByText('End this session?')).toBeNull()
  })

  it('the closing note rides along — input for the farewell', async () => {
    const ws = await joinAndEnter('boss')
    act(() => ws.receive({ event: 'state', state: state() }))
    fireEvent.click(screen.getByTitle(/End the session for everyone/))
    fireEvent.change(
      screen.getByPlaceholderText(/Great sprint planning/),
      { target: { value: '  proud of this team  ' } }
    )
    fireEvent.click(
      screen.getAllByRole('button', { name: 'End session' }).at(-1)!
    )
    expect(ws.last()).toEqual({
      action: 'end_session',
      text: 'proud of this team',
    })
  })

  const committedState = () =>
    state({
      rounds: {
        'SCRUM-1': {
          ticket_key: 'SCRUM-1',
          phase: 'committed',
          votes: { dev: 5 },
          discussion_notes: [],
          proposed_points: 5,
          proposed_comment: null,
          agent_log: [],
          last_chat_at: null,
          idle_review_sec: 30,
          committed: true,
          closed: false,
          timer_ends_at: null,
          analyzing: false,
        },
      },
    })

  it('committed tickets offer the Jira wrap-up — checked by default', async () => {
    const ws = await joinAndEnter('boss')
    act(() => ws.receive({ event: 'state', state: committedState() }))
    fireEvent.click(screen.getByTitle(/End the session for everyone/))
    expect(
      screen.getByText(/Post a wrap-up comment to each estimated ticket/)
    ).toBeTruthy()
    fireEvent.click(
      screen.getAllByRole('button', { name: 'End session' }).at(-1)!
    )
    expect(ws.last()).toEqual({
      action: 'end_session',
      post_jira: true,
    })
  })

  it('unchecking the wrap-up omits post_jira entirely', async () => {
    const ws = await joinAndEnter('boss')
    act(() => ws.receive({ event: 'state', state: committedState() }))
    fireEvent.click(screen.getByTitle(/End the session for everyone/))
    fireEvent.click(
      screen.getByLabelText(
        /Post a wrap-up comment to each estimated ticket/
      )
    )
    fireEvent.click(
      screen.getAllByRole('button', { name: 'End session' }).at(-1)!
    )
    expect(ws.last()).toEqual({ action: 'end_session' })
  })

  it('no committed tickets — no wrap-up offer, no flag', async () => {
    const ws = await joinAndEnter('boss')
    act(() => ws.receive({ event: 'state', state: state() }))
    fireEvent.click(screen.getByTitle(/End the session for everyone/))
    expect(
      screen.queryByText(/Post a wrap-up comment to each estimated ticket/)
    ).toBeNull()
    fireEvent.click(
      screen.getAllByRole('button', { name: 'End session' }).at(-1)!
    )
    expect(ws.last()).toEqual({ action: 'end_session' })
  })

  it('Keep going dismisses the modal — no send, room alive', async () => {
    const ws = await joinAndEnter('boss')
    act(() => ws.receive({ event: 'state', state: state() }))
    fireEvent.click(screen.getByTitle(/End the session for everyone/))
    fireEvent.click(screen.getByText('Keep going'))
    expect(screen.queryByText('End this session?')).toBeNull()
    expect(ws.sent.some((m) => m.action === 'end_session')).toBe(false)
    expect(screen.getByPlaceholderText(/Chat as/)).toBeTruthy()
  })

  it('voters never see the end-session control', async () => {
    const ws = await joinAndEnter('dev')
    act(() => ws.receive({ event: 'state', state: state() }))
    expect(
      screen.queryByTitle(/End the session for everyone/)
    ).toBeNull()
  })

  it('session_ended → celebration with the whole attendance roster', async () => {
    const ws = await joinAndEnter('dev')
    act(() => ws.receive({ event: 'state', state: state() }))
    act(() =>
      ws.receive({
        event: 'session_ended',
        message: 'Solid sprint planning — 3 tickets locked!',
        names: ['boss', 'dev', 'sam'],
        state: state(),
      })
    )
    expect(
      screen.getByText(farewellHeadline('abc'))
    ).toBeTruthy()
    // the facilitator's farewell — not a canned line
    expect(
      screen.getByText('Solid sprint planning — 3 tickets locked!')
    ).toBeTruthy()
    // 'sam' already left — attendance still credits her; names show
    // in the roster chip AND the floating backdrop, so multiple matches
    for (const n of ['boss', 'dev', 'sam']) {
      expect(screen.getAllByText(n).length).toBeGreaterThan(1)
    }
    // the room UI is gone — no vote cards, no chat box
    expect(screen.queryByPlaceholderText(/Chat as/)).toBeNull()
    act(() => ws.onclose?.({ code: 4405 }))
    // celebration survives its own socket's close
    expect(
      screen.getByText(farewellHeadline('abc'))
    ).toBeTruthy()
  })

  it('4405 with no event → dead screen, not the celebration', async () => {
    render(<Room sessionId="abc" onLeave={() => {}} />)
    const ws = MockWS.instances.at(-1)!
    await act(async () => {})
    act(() => ws.onclose?.({ code: 4405 }))
    expect(screen.getByText(/session has ended/i)).toBeTruthy()
    expect(screen.queryByText(/thanks to/i)).toBeNull()
  })
})

describe('copy recap', () => {
  it('the wrap-up copies the markdown recap to the clipboard', async () => {
    const writes: string[] = []
    vi.stubGlobal('navigator', {
      ...navigator,
      clipboard: { writeText: vi.fn(async (t: string) => { writes.push(t) }) },
    })
    const ws = await joinAndEnter('boss')
    const s = state({
      tickets: [
        {
          key: 'SCRUM-1', summary: 'Login page', description: '',
          type: 'Story', status: 'To Do', assignee: null,
          reporter: null, story_points: null, labels: [],
          sprint: null, comments: [], links: [], extra: {},
        },
      ],
      rounds: {
        'SCRUM-1': {
          ticket_key: 'SCRUM-1', phase: 'committed', votes: {},
          discussion_notes: [], proposed_points: 5,
          proposed_comment: null, agent_log: [], last_chat_at: null,
          idle_review_sec: 45, committed: true, closed: true,
        },
      },
    })
    act(() => ws.receive({ event: 'state', state: s }))
    act(() =>
      ws.receive({
        event: 'session_ended',
        message: null,
        names: ['boss', 'dev'],
        state: s,
      })
    )
    const btn = screen.getByRole('button', {
      name: 'Copy recap as markdown',
    })
    await act(async () => {
      fireEvent.click(btn)
    })
    expect(writes).toHaveLength(1)
    expect(writes[0]).toContain('# Planning poker recap — abc')
    expect(writes[0]).toContain('| SCRUM-1 | Login page | **5** |')
    expect(
      await screen.findByRole('button', { name: 'Copied!' })
    ).toBeTruthy()
  })
})
