import type { SessionState, Ticket } from './types'

export async function listTickets(jql?: string): Promise<Ticket[]> {
  const r = await fetch(
    `/api/tickets${jql ? `?jql=${encodeURIComponent(jql)}` : ''}`
  )
  if (!r.ok) throw new Error(`tickets: ${r.status}`)
  return r.json()
}

export async function askTickets(
  text: string
): Promise<{ jql: string; tickets: Ticket[]; error: string | null }> {
  const r = await fetch('/api/tickets/ask', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ text }),
  })
  if (!r.ok) {
    let detail = `ask: ${r.status}`
    try {
      detail = (await r.json()).detail ?? detail
    } catch {}
    throw new Error(detail)
  }
  return r.json()
}

export async function getTicket(key: string): Promise<Ticket> {
  const r = await fetch(`/api/tickets/${key}`)
  if (!r.ok) throw new Error(`ticket ${key}: ${r.status}`)
  return r.json()
}

export async function createSession(ticketKey: string): Promise<string> {
  const r = await fetch('/api/sessions', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ticket_key: ticketKey }),
  })
  if (!r.ok) throw new Error(`session: ${r.status}`)
  return (await r.json()).session_id
}

export async function listSessions(): Promise<SessionState[]> {
  const r = await fetch('/api/sessions')
  if (!r.ok) throw new Error(`sessions: ${r.status}`)
  return r.json()
}
