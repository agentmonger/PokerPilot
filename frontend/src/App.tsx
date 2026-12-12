import { useState } from 'react'
import { createSession } from './api'
import Room from './components/Room'

export default function App() {
  const [sessionId, setSessionId] = useState<string | null>(
    () => new URLSearchParams(window.location.search).get('session')
  )
  const [error, setError] = useState<string | null>(null)
  const [creating, setCreating] = useState(false)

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
        sessionStorage.setItem(`scrumai.creator.${id}`, '1')
        joinSession(id)
      })
      .catch((e) => setError(String(e)))
      .finally(() => setCreating(false))
  }

  if (sessionId) {
    return <Room sessionId={sessionId} onLeave={() => joinSession(null)} />
  }

  return (
    <div className="mx-auto max-w-md px-6 py-24">
      <header className="mb-8 text-center">
        <h1 className="text-3xl font-bold tracking-tight">ScrumAI</h1>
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
        {creating ? 'Creating…' : 'Create session'}
      </button>
      <p className="mt-4 text-center text-sm text-slate-500">
        Joining a session? Open the invite link your Scrum Master shared.
      </p>
    </div>
  )
}
