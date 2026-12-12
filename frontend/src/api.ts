// Copyright (C) 2026 PokerPilot contributors
// SPDX-License-Identifier: AGPL-3.0-only
import type { Ticket } from './types'

export async function getTicket(key: string): Promise<Ticket> {
  const r = await fetch(`/api/tickets/${key}`)
  if (!r.ok) throw new Error(`ticket ${key}: ${r.status}`)
  return r.json()
}

export async function createSession(): Promise<string> {
  const r = await fetch('/api/sessions', { method: 'POST' })
  if (!r.ok) throw new Error(`session: ${r.status}`)
  return (await r.json()).session_id
}
