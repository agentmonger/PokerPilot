import { useEffect, useState } from 'react'
import { askTickets, createSession, listSessions, listTickets } from './api'
import Room from './components/Room'
import VoiceBar from './components/VoiceBar'
import type { SessionState, Ticket } from './types'

// preset JQL — generic clauses that work on any Jira project
const PRESETS: { label: string; jql: string }[] = [
  { label: 'Project backlog', jql: '' },
  { label: 'Unestimated', jql: '"Story point estimate" IS EMPTY' },
  { label: 'Current sprint', jql: 'sprint in openSprints()' },
  { label: 'To Do / Backlog', jql: 'status in ("To Do", Backlog)' },
  { label: 'Assigned to me', jql: 'assignee = currentUser()' },
  { label: 'Stories only', jql: 'issuetype = Story' },
]

// plain words -> summary search; anything with JQL operators -> raw JQL
const toJql = (text: string) =>
  /[=~()]|\s(in|and|or|not|is)\s/i.test(text)
    ? text
    : `summary ~ "${text.replace(/"/g, '')}"`

export default function App() {
  const [tickets, setTickets] = useState<Ticket[]>([])
  const [sessions, setSessions] = useState<SessionState[]>([])
  const [sessionId, setSessionId] = useState<string | null>(
    () => new URLSearchParams(window.location.search).get('session')
  )
  const [error, setError] = useState<string | null>(null)
  const [queryInput, setQueryInput] = useState('')
  const [searched, setSearched] = useState(false)

  const loadTickets = (jql?: string) =>
    listTickets(jql)
      .then((t) => {
        setTickets(t)
        setSearched(true)
      })
      .catch((e) => setError(String(e)))

  const runQuery = () => loadTickets(toJql(queryInput.trim()) || undefined)

  const [asking, setAsking] = useState(false)
  const askAI = (text = queryInput) => {
    const q = text.trim()
    if (!q || asking) return
    setQueryInput(q)
    setAsking(true)
    askTickets(q)
      .then((r) => {
        setQueryInput(r.jql) // show the generated JQL — editable, teachable
        setTickets(r.tickets)
        setSearched(true)
        if (r.error) setError(r.error)
      })
      .catch((e) => setError(String(e)))
      .finally(() => setAsking(false))
  }

  useEffect(() => {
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
          {error}
        </div>
      )}

      {/* ticket filter: preset JQL or free text */}
      <div className="mb-6 flex gap-2">
        <select
          value=""
          onChange={(e) => {
            if (!e.target.value) return loadTickets()
            setQueryInput(e.target.value)
            loadTickets(e.target.value)
          }}
          className="rounded-lg border border-slate-700 bg-slate-950 px-2 py-2 text-sm text-slate-300"
        >
          {PRESETS.map((p) => (
            <option key={p.label} value={p.jql}>
              {p.label}
            </option>
          ))}
        </select>
        <input
          value={queryInput}
          onChange={(e) => setQueryInput(e.target.value)}
          onKeyDown={(e) => e.key === 'Enter' && runQuery()}
          placeholder='JQL, keywords, or plain English for Ask AI'
          className="flex-1 rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm outline-none focus:border-indigo-500"
        />
        <button
          onClick={runQuery}
          className="rounded-lg bg-slate-700 px-4 py-2 text-sm font-semibold hover:bg-slate-600"
        >
          Search
        </button>
        <button
          onClick={() => askAI()}
          disabled={asking}
          className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold hover:bg-indigo-500 disabled:opacity-40"
          title="Let the AI translate plain English into JQL and run it"
        >
          {asking ? 'Thinking…' : 'Ask AI'}
        </button>
        <VoiceBar onText={askAI} onError={setError} />
      </div>

      {!searched && (
        <p className="text-sm text-slate-500">
          Pick a preset or type a query above — JQL, keywords, or plain
          English with Ask AI — to load tickets.
        </p>
      )}
      {searched && tickets.length === 0 && (
        <p className="text-sm text-slate-500">No tickets match that query.</p>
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
