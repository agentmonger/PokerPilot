// Copyright (C) 2026 PokerPilot contributors
// SPDX-License-Identifier: AGPL-3.0-only
import { useState } from 'react'
import { createSession } from './api'
import Room from './components/Room'

export default function App() {
  const [sessionId, setSessionId] = useState<string | null>(
    () => new URLSearchParams(window.location.search).get('session')
  )
  const [error, setError] = useState<string | null>(null)
  const [creating, setCreating] = useState(false)
  const [joinId, setJoinId] = useState('')

  const joinSession = (id: string | null) => {
    setSessionId(id)
    const url = id ? `?session=${id}` : window.location.pathname
    window.history.replaceState(null, '', url)
  }

  const create = () => {
    setCreating(true)
    createSession()
      .then((id) => {
        // whoever creates the session is its Scrum Master — the room
        // joins them with the role flag; link-joiners never get one
        sessionStorage.setItem(`pokerpilot.creator.${id}`, '1')
        joinSession(id)
      })
      .catch((e) => setError(String(e)))
      .finally(() => setCreating(false))
  }

  // accept a raw session ID or a pasted invite link — people share both
  const joinExisting = () => {
    const m = joinId.match(/[?&]session=([\w-]+)/)
    const id = (m ? m[1] : joinId).trim()
    if (id) joinSession(id)
  }

  if (sessionId) {
    return <Room sessionId={sessionId} onLeave={() => joinSession(null)} />
  }

  return (
    <div className="mx-auto max-w-md px-6 py-24">
      <header className="mb-8 text-center">
        <h1 className="text-3xl font-bold tracking-tight">PokerPilot</h1>
        <p className="mt-2 text-slate-400">
          AI Scrum Master — create a session, search your Jira backlog
          inside it, and share the invite link. The team estimates each
          ticket together, one round at a time.
        </p>
      </header>
      {error && (
        <div className="mb-4 rounded-lg border border-red-800 bg-red-950/50 p-3 text-sm text-red-300">
          {error}
        </div>
      )}
      <button
        onClick={create}
        disabled={creating}
        className="w-full rounded-lg bg-indigo-600 py-3 font-semibold hover:bg-indigo-500 disabled:opacity-40"
      >
        {creating ? 'Creating…' : 'Create session — as Scrum Master'}
      </button>
      <div className="mt-6 border-t border-slate-800 pt-6">
        <p className="mb-3 text-sm text-slate-400">
          Have a session ID or invite link?
        </p>
        <div className="flex gap-2">
          <input
            value={joinId}
            onChange={(e) => setJoinId(e.target.value)}
            onKeyDown={(e) => e.key === 'Enter' && joinExisting()}
            placeholder="Session ID or link"
            className="flex-1 rounded-lg border border-slate-700 bg-slate-900 px-4 py-2 text-sm outline-none focus:border-indigo-500"
          />
          <button
            onClick={joinExisting}
            disabled={!joinId.trim()}
            className="rounded-lg bg-slate-700 px-4 py-2 text-sm font-semibold hover:bg-slate-600 disabled:opacity-40"
          >
            Join
          </button>
        </div>
        <p className="mt-3 text-center text-xs text-slate-500">
          You'll join as a voter — the Scrum Master can delegate the
          role in-session.
        </p>
      </div>
    </div>
  )
}
