// @vitest-environment jsdom
// Edge suite — App-level routing: the invite-link paste path, the
// ?session= URL bootstrap, and that Join routes into a Room (not
// silently swallowing a bad id — the room's own 4404 flow handles it).
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
} from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../src/App'

// Room opens a WebSocket on mount — stub it so tests stay offline
class StubWS {
  static OPEN = 1
  readyState = 0
  onopen = null
  onmessage = null
  onclose = null
  onerror = null
  constructor(_url: string) {}
  send() {}
  close() {}
}
vi.stubGlobal('WebSocket', StubWS)
vi.stubGlobal('speechSynthesis', { cancel: vi.fn(), speak: vi.fn() })
Element.prototype.scrollTo = () => {}

beforeEach(() => {
  sessionStorage.clear()
  window.history.replaceState(null, '', '/')
})
afterEach(cleanup)

describe('App routing', () => {
  it('home renders create + join affordances', () => {
    render(<App />)
    expect(screen.getByText(/PokerPilot/)).toBeTruthy()
    expect(
      screen.getByRole('button', { name: /Create a session/ })
    ).toBeTruthy()
    expect(
      screen.getByPlaceholderText('Session ID or link')
    ).toBeTruthy()
  })

  it('pasting an invite link routes into the matching room', async () => {
    render(<App />)
    const input = screen.getByPlaceholderText('Session ID or link')
    fireEvent.change(input, {
      target: { value: 'http://x/?session=abc12345' },
    })
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Join' }))
    })
    expect(screen.getByText('Join session abc12345')).toBeTruthy()
    expect(window.location.search).toContain('session=abc12345')
  })

  it('a raw id joins the same way', async () => {
    render(<App />)
    const input = screen.getByPlaceholderText('Session ID or link')
    fireEvent.change(input, { target: { value: 'zz99' } })
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Join' }))
    })
    expect(screen.getByText('Join session zz99')).toBeTruthy()
  })

  it('empty input keeps Join disabled — no empty session route', () => {
    render(<App />)
    const btn = screen.getByRole('button', { name: 'Join' })
    expect((btn as HTMLButtonElement).disabled).toBe(true)
  })

  it('?session= in the URL boots straight into the room', () => {
    window.history.replaceState(null, '', '/?session=fromurl')
    render(<App />)
    expect(screen.getByText('Join session fromurl')).toBeTruthy()
  })

  it('entry screens wear the drifting-card backdrop', () => {
    render(<App />)
    // home — deck values float behind the form (aria-hidden texture)
    expect(document.querySelector('[aria-hidden]')).toBeTruthy()
    cleanup()
    // the join screen carries it too — the invite link IS the product's
    // front door for teammates
    window.history.replaceState(null, '', '/?session=zz99')
    render(<App />)
    expect(document.querySelector('[aria-hidden]')).toBeTruthy()
  })
})
