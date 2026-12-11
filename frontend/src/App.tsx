import { useEffect, useState } from 'react'
import { createSession, listSessions, listTickets } from './api'
import Room from './components/Room'
import type { SessionState, Ticket } from './types'

export default function App() {
  const [tickets, setTickets] = useState<Ticket[]>([])
  const [sessions, setSessions] = useState<SessionState[]>([])
  const [sessionId, setSessionId] = useState<string | null>(
    () => new URLSearchParams(window.location.search).get('session')
  )
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    listTickets().then(setTickets).catch((e) => setError(String(e)))
    const loadSessions = () =>
      listSessions().then(setSessions).catch(() => {})
    loadSessions()
    const t = setInterval(loadSessions, 5000)
    return () => clearInterval(t)
  }, [])

  const openTicket = (key: string) => {
    const open = openSessionFor(key)
    if (open) {
      joinSession(open.session_id)
    } else {
      createSession(key).then(joinSession).catch((e) => setError(String(e)))
    }
  }

  const openSessionFor = (key: string) =>
    sessions.find((s) => s.ticket_key === key && s.phase !== 'committed')

  const joinSession = (id: string | null) => {
    setSessionId(id)
    const url = id ? `?session=${id}` : window.location.pathname
    window.history.replaceState(null, '', url)
  }

  if (sessionId) {
    return <Room sessionId={sessionId} onLeave={() => joinSession(null)} />
  }

  return (
    <div className="mx-auto max-w-3xl px-6 py-10">
      <header className="mb-8">
        <h1 className="text-3xl font-bold tracking-tight">ScrumAI</h1>
        <p className="mt-1 text-slate-400">
          AI Scrum Master — pick a ticket to start a Planning Poker session.
        </p>
      </header>

      {error && (
        <div className="mb-4 rounded-lg border border-red-800 bg-red-950/50 p-3 text-sm text-red-300">
          Backend unreachable: {error}. Is uvicorn running on :8000?
        </div>
      )}

      <ul className="space-y-3">
        {tickets.map((t) => {
          const open = openSessionFor(t.key)
          return (
          <li
            key={t.key}
            className="flex items-center justify-between rounded-xl border border-slate-800 bg-slate-900 p-4"
          >
            <div>
              <div className="flex items-center gap-2">
                <span className="font-mono text-sm text-indigo-400">
                  {t.key}
                </span>
                <span className="rounded bg-slate-800 px-2 py-0.5 text-xs text-slate-300">
                  {t.type}
                </span>
                {t.story_points != null && (
                  <span className="rounded bg-emerald-900 px-2 py-0.5 text-xs text-emerald-300">
                    {t.story_points} SP
                  </span>
                )}
                {open && (
                  <span className="rounded bg-amber-900 px-2 py-0.5 text-xs text-amber-300">
                    live — {open.phase}
                  </span>
                )}
              </div>
              <p className="mt-1 font-medium">{t.summary}</p>
            </div>
            <button
              onClick={() => openTicket(t.key)}
              className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold hover:bg-indigo-500"
            >
              {open ? 'Join session' : 'Estimate'}
            </button>
          </li>
          )
        })}
      </ul>
    </div>
  )
}
