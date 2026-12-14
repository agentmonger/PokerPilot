// Copyright (C) 2026 PokerPilot contributors
// SPDX-License-Identifier: AGPL-3.0-only
import type { Ticket } from './types'

async function fail(r: Response, fallback: string): Promise<never> {
  let detail = ''
  try {
    const d = (await r.json()).detail
    if (typeof d === 'string') detail = d  // 422 bodies are arrays — skip
  } catch {
    // non-JSON error body — keep the fallback
  }
  throw new Error(detail || `${fallback}: ${r.status}`)
}

export async function getTicket(key: string): Promise<Ticket> {
  const r = await fetch(`/api/tickets/${key}`)
  if (!r.ok) await fail(r, `ticket ${key}`)
  return r.json()
}

export async function createSession(): Promise<string> {
  const r = await fetch('/api/sessions', { method: 'POST' })
  if (!r.ok) await fail(r, 'session')
  return (await r.json()).session_id
}
