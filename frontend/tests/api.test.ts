// Edge suite — api.ts fetch contracts: error paths must throw (silent
// undefined would poison Room's ticket state), shapes must pass through.
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createSession, getTicket } from '../src/api'

const stubFetch = (impl: typeof fetch) => {
  vi.stubGlobal('fetch', vi.fn(impl))
  return fetch as ReturnType<typeof vi.fn>
}

afterEach(() => vi.unstubAllGlobals())

describe('getTicket', () => {
  it('200 → parsed ticket', async () => {
    stubFetch(async () =>
      new Response(JSON.stringify({ key: 'SCRUM-1' }), { status: 200 })
    )
    expect(await getTicket('SCRUM-1')).toMatchObject({ key: 'SCRUM-1' })
    expect(fetch).toHaveBeenCalledWith('/api/tickets/SCRUM-1')
  })

  it('404 → throws with the status in the message', async () => {
    stubFetch(async () => new Response('no', { status: 404 }))
    await expect(getTicket('GONE-9')).rejects.toThrow('404')
  })

  it('network error propagates (Room catches it, ticket stays null)', async () => {
    stubFetch(async () => {
      throw new TypeError('failed to fetch')
    })
    await expect(getTicket('K')).rejects.toThrow('failed to fetch')
  })
})

describe('createSession', () => {
  it('200 → returns session_id from the body', async () => {
    stubFetch(async () =>
      new Response(JSON.stringify({ session_id: 'abc123' }), {
        status: 200,
      })
    )
    expect(await createSession()).toBe('abc123')
    expect(fetch).toHaveBeenCalledWith('/api/sessions', {
      method: 'POST',
    })
  })

  it('500 → throws, caller shows the error', async () => {
    stubFetch(async () => new Response('boom', { status: 500 }))
    await expect(createSession()).rejects.toThrow('500')
  })
})
