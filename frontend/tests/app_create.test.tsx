// @vitest-environment jsdom
// Edge suite — session creation paths: the creator flag that makes
// you Scrum Master, the backend-failure surface, and URL bookkeeping.
// Separate file from app.test.tsx because the api mock must be
// registered at module top level to intercept App's own import.
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
} from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import App from '../src/App'

const createSession = vi.fn()
vi.mock('../src/api', () => ({
  createSession: (...args: unknown[]) => createSession(...args),
  getTicket: vi.fn(async () => null),
}))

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

afterEach(() => {
  cleanup()
  sessionStorage.clear()
  window.history.replaceState(null, '', '/')
  createSession.mockReset()
})

describe('create session', () => {
  it('creator is flagged SM for the new session, then routed in', async () => {
    createSession.mockResolvedValue('newroom1')
    render(<App />)
    await act(async () => {
      fireEvent.click(
        screen.getByRole('button', { name: /Create a session/ })
      )
    })
    // the creator flag is how the Room knows to join as SM
    expect(sessionStorage.getItem('pokerpilot.creator.newroom1')).toBe(
      '1'
    )
    expect(screen.getByText('Join session newroom1')).toBeTruthy()
    expect(window.location.search).toContain('session=newroom1')
  })

  it('backend failure → error shown, stays on home, no flag set', async () => {
    createSession.mockRejectedValue(new Error('session: 500'))
    render(<App />)
    await act(async () => {
      fireEvent.click(
        screen.getByRole('button', { name: /Create a session/ })
      )
    })
    expect(screen.getByText(/session: 500/)).toBeTruthy()
    expect(screen.getByText(/PokerPilot/)).toBeTruthy() // still home
    expect(
      [...Array(sessionStorage.length).keys()].some((i) =>
        sessionStorage.key(i)?.startsWith('pokerpilot.creator.')
      )
    ).toBe(false)
  })
})
