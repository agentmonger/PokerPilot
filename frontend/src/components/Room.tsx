// Copyright (C) 2026 PokerPilot contributors
// SPDX-License-Identifier: AGPL-3.0-only
import { useEffect, useRef, useState } from 'react'
import type { RoundState, ServerMessage, SessionState, Ticket } from '../types'
import { FIBONACCI_DECK } from '../types'
import { getTicket } from '../api'
import { useAgentVoice } from '../hooks/useAgentVoice'
import VoiceBar from './VoiceBar'

import { looksLikeJQL } from '../lib/jql'

// preset JQL for the in-session search — '' = the configured default
const PRESETS: { label: string; jql: string }[] = [
  { label: 'Project backlog', jql: '' },
  { label: 'Unestimated', jql: '"Story point estimate" IS EMPTY' },
  { label: 'Current sprint', jql: 'sprint in openSprints()' },
  { label: 'To Do / Backlog', jql: 'status in ("To Do", Backlog)' },
  { label: 'Assigned to me', jql: 'assignee = currentUser()' },
  { label: 'Stories only', jql: 'issuetype = Story' },
]

export default function Room({
  sessionId,
  onLeave,
}: {
  sessionId: string
  onLeave: () => void
}) {
  const [state, setState] = useState<SessionState | null>(null)
  const [ticket, setTicket] = useState<Ticket | null>(null)
  const [joined, setJoined] = useState(false)
  // join requested but the SM hasn't approved yet
  const [awaiting, setAwaiting] = useState(false)
  const [name, setName] = useState('')
  const [deadMsg, setDeadMsg] = useState(
    'This session is closed — ask your Scrum Master for a fresh invite link or session ID.'
  )
  const [chat, setChat] = useState('')
  const [pm, setPm] = useState(false) // chat → private 1:1 with the facilitator
  const [error, setError] = useState<string | null>(null)
  const [wsDead, setWsDead] = useState(false)
  const [whispers, setWhispers] = useState<string[]>([])
  const [tts, setTts] = useState(false)
  const [copied, setCopied] = useState(false)
  const [queryInput, setQueryInput] = useState('')
  const [asking, setAsking] = useState(false)
  // a closed round the user opened to inspect its log (active round wins)
  const [viewing, setViewing] = useState<string | null>(null)
  // a ticket being browsed (read-only peek) — any participant can
  // pre-read upcoming tickets without disturbing the active round
  const [peek, setPeek] = useState<string | null>(null)
  // two-tap confirm for removing a ticket whose round is still open —
  // a stray click shouldn't kill a live estimation
  const [confirmRemove, setConfirmRemove] = useState<string | null>(null)
  // commit-review modal — the SM reads/edits everything before it posts.
  // commentDraftKey ties the edited comment to the proposal it was
  // written for — without it a stale draft from round A would post
  // verbatim onto round B's ticket
  const [reviewOpen, setReviewOpen] = useState(false)
  const [commentDraft, setCommentDraft] = useState('')
  const [commentDraftKey, setCommentDraftKey] = useState('')
  const [changeDrafts, setChangeDrafts] = useState<Record<string, string>>({})
  const [droppedIds, setDroppedIds] = useState<string[]>([])
  const [analyzing, setAnalyzing] = useState(false)
  const [applyResult, setApplyResult] = useState<string | null>(null)
  // the idle cue needs a clock — 5s ticks re-evaluate "ready for review"
  const [nowTick, setNowTick] = useState(Date.now())
  useEffect(() => {
    const i = setInterval(() => setNowTick(Date.now()), 5000)
    return () => clearInterval(i)
  }, [])
  const wsRef = useRef<WebSocket | null>(null)
  // identity captured at join — replayed on reconnect so a dropped
  // socket rejoins the session instead of landing back on Join.
  // uid is a per-tab token: the server uses it to tell a real
  // reconnect from a stranger typing an already-taken name
  const joinRef = useRef<{
    name: string
    isSM: boolean
    uid: string
  } | null>(null)
  const logRef = useRef<HTMLDivElement>(null)

  // WebSocket lifecycle — reconnects with bounded backoff; a dropped
  // socket (backend restart, flaky network) used to blackhole sends and
  // leave "Thinking…" spinning forever. Rejoins under the same identity
  // on reconnect so the session continues transparently.
  useEffect(() => {
    const proto = location.protocol === 'https:' ? 'wss' : 'ws'
    let closedByUs = false
    let retries = 0
    let retryTimer: number | undefined
    // refresh shouldn't eject you — rejoin under the stored identity
    // (sessionStorage is per-tab: invite links in a new tab still
    // land on the Join screen for THEIR own name)
    const saved = sessionStorage.getItem(`pokerpilot.join.${sessionId}`)
    if (saved) {
      try {
        const j = JSON.parse(saved)
        j.uid ||= crypto.randomUUID() // heal identities saved pre-uid
        joinRef.current = j
        setName(j.name)
        setJoined(true)
      } catch {
        sessionStorage.removeItem(`pokerpilot.join.${sessionId}`)
      }
    }
    const connect = () => {
      const ws = new WebSocket(`${proto}://${location.host}/ws/${sessionId}`)
      wsRef.current = ws
      ws.onopen = () => {
        retries = 0
        setError(null)
        const j = joinRef.current
        if (j) {
          ws.send(
            JSON.stringify({
              action: 'join',
              name: j.name,
              is_scrum_master: j.isSM,
              uid: j.uid,
            })
          )
        }
      }
      ws.onmessage = (e) => {
        const msg: ServerMessage = JSON.parse(e.data)
        if (msg.event === 'joined' && msg.message) {
          // server-assigned name — may be suffixed (dev2) if ours was
          // taken; display + persist it so reconnects stay consistent.
          // identity is only SAVED once admitted — a pending joiner's
          // refresh lands back on the join form, not the room
          setName(msg.message)
          if (joinRef.current) {
            joinRef.current.name = msg.message
            sessionStorage.setItem(
              `pokerpilot.join.${sessionId}`,
              JSON.stringify(joinRef.current)
            )
          }
          setAwaiting(false)
          setJoined(true)
        }
        if (msg.event === 'error') {
          setError(msg.message ?? 'Something went wrong')
          setAsking(false)
          setAwaiting(false) // e.g. the SM declined — back to the form
          setTimeout(() => setError(null), 4000)
        }
        if (msg.event === 'whisper' && msg.message) {
          setWhispers((w) => [...w, msg.message!])
        }
        // review extraction finished — the modal leaves "analyzing"
        if (msg.event === 'reviewed') {
          setAnalyzing(false)
        }
        // batch submit came back — show the result inside the modal
        if (msg.event === 'changes_applied' && msg.message) {
          setApplyResult(msg.message)
        }
        if (msg.state) {
          setState(msg.state)
          setAsking(false)
        }
      }
      // backend closes 4404 for unknown session ids — e.g. a stale invite
      // link. Anything else is a dropped connection worth retrying.
      ws.onclose = (e) => {
        setAsking(false)
        if (closedByUs) return
        // a STALE socket's close (StrictMode remount, superseded retry)
        // must not clear a newer live connection's ref — guard by
        // identity, and skip retrying when a newer socket already won
        if (wsRef.current === ws) wsRef.current = null
        else if (wsRef.current) return
        if (e.code === 4404 || e.code === 4403) {
          sessionStorage.removeItem(`pokerpilot.join.${sessionId}`)
          joinRef.current = null
          setWsDead(true)
          setDeadMsg(
            e.code === 4403
              ? 'You were removed from the session by the Scrum Master.'
              : 'This session is closed — ask your Scrum Master for a fresh invite link or session ID.'
          )
          return
        }
        if (retries++ < 8) {
          setError('Connection lost — reconnecting…')
          retryTimer = window.setTimeout(connect, 1000 * Math.min(retries, 5))
        } else {
          setWsDead(true)
          setError('Connection lost — refresh or ask for a new invite.')
        }
      }
    }
    connect()
    return () => {
      closedByUs = true
      window.clearTimeout(retryTimer)
      wsRef.current?.close()
      wsRef.current = null
    }
  }, [sessionId])

  // fetch the active ticket's details whenever the round changes
  const activeKey = state?.active_ticket ?? null
  useEffect(() => {
    if (!activeKey) {
      setTicket(null)
      return
    }
    const listed = state?.tickets.find((t) => t.key === activeKey)
    if (listed) {
      setTicket(listed)
      return
    }
    getTicket(activeKey).then(setTicket).catch(() => {})
  }, [activeKey, state?.tickets])

  // explicit "View log" wins over the active round — otherwise the
  // click looks dead whenever another round is open
  const round: RoundState | null =
    (viewing && state?.rounds[viewing]) ||
    (activeKey && state?.rounds[activeKey]) ||
    null
  const roundIsActive = !!activeKey && activeKey === round?.ticket_key
  // "ready for review": discussion had real messages AND went quiet —
  // tells the SM they can review instead of asking "are you done?"
  const readyForReview =
    round?.phase === 'refining' &&
    round.last_chat_at != null &&
    nowTick - round.last_chat_at * 1000 >
      (round.idle_review_sec ?? 45) * 1000
  const peeked = peek
    ? state?.tickets.find((t) => t.key === peek)
    : undefined
  // the SM-edited comment is only sent when it still belongs to THIS
  // proposal — a stale draft from an earlier round must never post
  const commentForSend =
    round &&
    commentDraft.trim() &&
    commentDraftKey ===
      `${round.ticket_key}:${round.proposed_comment ?? ''}`
      ? commentDraft.trim()
      : undefined

  // voice output lives in hooks/useAgentVoice + ../voice — delete to remove
  useAgentVoice(tts, round?.agent_log ?? state?.agent_log, whispers)

  // auto-scroll agent log
  useEffect(() => {
    logRef.current?.scrollTo(0, logRef.current.scrollHeight)
  }, [round?.agent_log.length, state?.agent_log.length])

  const send = (payload: object) => {
    const ws = wsRef.current
    if (ws?.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify(payload))
      return
    }
    // dead socket — never leave a spinner running on a send that
    // went nowhere; the reconnect loop is already working
    setAsking(false)
    flashError('Not connected — retry in a moment.')
  }

  const flashError = (m: string) => {
    setError(m)
    setTimeout(() => setError(null), 4000)
  }

  // invite link — the ?session= URL drops teammates straight onto the
  // join screen, skipping the ticket list entirely
  const copyInvite = async () => {
    try {
      await navigator.clipboard.writeText(window.location.href)
    } catch {
      const el = document.createElement('textarea')
      el.value = window.location.href
      document.body.appendChild(el)
      el.select()
      document.execCommand('copy')
      el.remove()
    }
    setCopied(true)
    setTimeout(() => setCopied(false), 2000)
  }

  const search = (text: string, ask = false) => {
    setAsking(true)
    send({ action: 'search', text, ask })
  }

  const myName = name.trim()
  // whoever created the session joins as its Scrum Master — a marker
  // set by App's create flow; link-joiners have no flag and stay voters
  const isCreator = !!sessionStorage.getItem(`pokerpilot.creator.${sessionId}`)
  // role comes from server state, not the join flag — delegation can
  // change it mid-session and refresh must reflect the truth
  const isSM =
    state?.participants.find((p) => p.name === myName)?.is_scrum_master ??
    (isCreator && joined)
  const iVoted = myName in (round?.votes ?? {})
  const revealed =
    round?.phase === 'revealed' ||
    round?.phase === 'discussion' ||
    round?.phase === 'proposed' ||
    round?.phase === 'committed'
  const covered = Object.values(state?.rounds ?? {}).filter((r) => r.closed)
  const committed = covered.filter((r) => r.committed)
  const totalSP = committed.reduce((s, r) => s + (r.proposed_points ?? 0), 0)
  // tickets that arrived already estimated — a different kind of "done":
  // no round needed unless the SM re-estimates (a committed round on one
  // counts under committed, not here)
  const preSet = (state?.tickets ?? []).filter(
    (t) => t.story_points != null && !state?.rounds[t.key]?.committed
  )
  const preSetSP = preSet.reduce((s, t) => s + (t.story_points ?? 0), 0)
  const devCount =
    state?.participants.filter((p) => !p.is_scrum_master).length ?? 0
  const smCount = (state?.participants.length ?? 0) - devCount

  if (!joined) {
    // a dead session (4404 gone / 4403 removed) — the form can't do
    // anything, so offer a way home instead of a disabled button
    if (wsDead) {
      return (
        <div className="mx-auto max-w-md px-6 py-24">
          <h2 className="mb-6 text-2xl font-bold">
            Join session {sessionId}
          </h2>
          <p className="mb-6 rounded-lg border border-rose-800 bg-rose-950/60 px-4 py-2 text-sm text-rose-200">
            {deadMsg}
          </p>
          <button
            onClick={onLeave}
            className="w-full rounded-lg bg-indigo-600 py-2 font-semibold hover:bg-indigo-500"
          >
            ← Back to home
          </button>
        </div>
      )
    }
    return (
      <div className="mx-auto max-w-md px-6 py-24">
        <h2 className="mb-6 text-2xl font-bold">Join session {sessionId}</h2>
        <input
          value={name}
          onChange={(e) => setName(e.target.value)}
          placeholder="Your name"
          className="mb-3 w-full rounded-lg border border-slate-700 bg-slate-900 px-4 py-2 outline-none focus:border-indigo-500"
        />
        {isCreator ? (
          <p className="mb-4 text-sm text-amber-300">
            You created this session — you'll join as the Scrum Master.
          </p>
        ) : (
          <p className="mb-4 text-sm text-slate-400">
            You'll join as a voter — the Scrum Master can hand you the
            role in-session if needed.
          </p>
        )}
        <button
          disabled={!myName || wsDead || awaiting}
          onClick={() => {
            joinRef.current = {
              name: myName,
              isSM: isCreator,
              uid: crypto.randomUUID(),
            }
            send({
              action: 'join',
              name: myName,
              is_scrum_master: isCreator,
              uid: joinRef.current.uid,
            })
            setAwaiting(true)
          }}
          className="w-full rounded-lg bg-indigo-600 py-2 font-semibold hover:bg-indigo-500 disabled:opacity-40"
        >
          Join
        </button>
        {awaiting && (
          <p className="mt-3 text-center text-sm text-indigo-300">
            Waiting for the Scrum Master to let you in…
          </p>
        )}
      </div>
    )
  }

  return (
    <div className="mx-auto grid max-w-6xl grid-cols-1 gap-6 px-6 py-8 lg:grid-cols-3">
      {/* left column: search, tickets, active round, participants, summary */}
      <div className="space-y-6 lg:col-span-2">
        {/* sticky toolbar — session header, stats, banners and the SM's
            search stay pinned while the bucket scrolls beneath them */}
        <div className="sticky top-0 z-10 space-y-4 bg-slate-950/95 pb-4 backdrop-blur-sm">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-3">
            <h2 className="font-mono text-lg text-indigo-400">
              session {sessionId}
            </h2>
            <span className="rounded-full bg-indigo-950/80 px-3 py-0.5 text-xs text-indigo-300">
              You're {myName}
              {isSM ? ' (Scrum Master)' : ' (voter)'}
            </span>
          </div>
          <div className="flex items-center gap-3">
            {/* invite link — visible, copyable; teammates need this to join */}
            <div className="flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 py-1 pl-3 pr-1">
              <span className="text-xs font-medium text-slate-400">
                Invite:
              </span>
              <input
                readOnly
                value={window.location.href}
                onFocus={(e) => e.target.select()}
                className="w-56 bg-transparent font-mono text-xs text-indigo-300 outline-none"
              />
              <button
                onClick={copyInvite}
                title="Copy a link that drops teammates straight into this session"
                className={`rounded-md px-2.5 py-1 text-xs font-medium text-white ${
                  copied
                    ? 'bg-emerald-600'
                    : 'bg-indigo-600 hover:bg-indigo-500'
                }`}
              >
                {copied ? 'Copied!' : 'Copy'}
              </button>
            </div>
            <button
              onClick={() => {
                sessionStorage.removeItem(`pokerpilot.join.${sessionId}`)
                joinRef.current = null
                onLeave()
              }}
              className="text-sm text-slate-400 hover:text-slate-200"
            >
              ← Leave
            </button>
          </div>
        </div>

        {/* session stats — compact headline: people, bucket, progress */}
        {state && (
          <p className="-mt-3 text-xs text-slate-500">
            {smCount > 0 ? `${smCount} SM + ` : ''}
            {devCount} dev{devCount === 1 ? '' : 's'} ·{' '}
            {state.tickets.length} in bucket · {covered.length} covered ·{' '}
            {totalSP} SP committed
            {preSetSP > 0 && ` · ${preSetSP} SP already set`}
          </p>
        )}

        {error && (
          <div className="rounded-lg border border-rose-800 bg-rose-950/60 px-4 py-2 text-sm text-rose-200">
            {error}
          </div>
        )}

        {/* SM role hand-off — the nominee must accept; a delegation
            offer survives only until answered or replaced */}
        {state?.delegate_offer === myName && (
          <div className="flex items-center justify-between rounded-lg border border-amber-700 bg-amber-950/60 px-4 py-2 text-sm text-amber-200">
            <span>The Scrum Master wants to hand you the role.</span>
            <div className="flex gap-2">
              <button
                onClick={() => send({ action: 'accept_delegate' })}
                className="rounded-md bg-amber-600 px-3 py-1 text-xs font-semibold text-white hover:bg-amber-500"
              >
                Accept
              </button>
              <button
                onClick={() => send({ action: 'decline_delegate' })}
                className="rounded-md bg-slate-700 px-3 py-1 text-xs font-semibold hover:bg-slate-600"
              >
                Decline
              </button>
            </div>
          </div>
        )}

        {/* leaderless session — SM left without delegating; anyone
            present can take the role */}
        {joined &&
          !!state &&
          !state.participants.some((p) => p.is_scrum_master) &&
          state.participants.some((p) => p.name === myName) && (
            <div className="flex items-center justify-between rounded-lg border border-indigo-800 bg-indigo-950/60 px-4 py-2 text-sm text-indigo-200">
              <span>There's no Scrum Master in this session.</span>
              <button
                onClick={() => send({ action: 'claim_sm' })}
                className="rounded-md bg-indigo-600 px-3 py-1 text-xs font-semibold text-white hover:bg-indigo-500"
              >
                Take the role
              </button>
            </div>
          )}

        {/* agent-proposed ticket edits — the model queues what the
            discussion says should change on the ticket; nothing writes
            to Jira until the SM approves each item */}
        {isSM && !!(state?.proposed_changes ?? []).length && (
          <div className="rounded-lg border border-amber-800 bg-amber-950/50 px-4 py-3 text-sm">
            <div className="mb-2 flex items-center justify-between">
              <p className="font-medium text-amber-200">
                Proposed ticket changes
              </p>
              <button
                onClick={() => {
                  setCommentDraft(round?.proposed_comment ?? '')
                  setCommentDraftKey(
                    round
                      ? `${round.ticket_key}:${round.proposed_comment ?? ''}`
                      : ''
                  )
                  setChangeDrafts({})
                  setDroppedIds([])
                  setAnalyzing(false)
                  setApplyResult(null)
                  setReviewOpen(true)
                }}
                className="rounded-md border border-amber-700 px-2 py-0.5 text-xs text-amber-300 hover:bg-amber-900/50"
              >
                Review &amp; edit
              </button>
            </div>
            <ul className="space-y-1">
              {(state?.proposed_changes ?? []).map((c) => (
                <li key={c.id} className="text-xs text-slate-300">
                  <span className="font-mono text-indigo-400">
                    {c.ticket_key} · {c.field}
                  </span>
                  {c.reason && (
                    <span className="text-slate-500"> — {c.reason}</span>
                  )}
                </li>
              ))}
            </ul>
          </div>
        )}

        {/* join requests awaiting SM approval — every newcomer waits
            here; the SM can ping an existing participant before deciding */}
        {isSM && !!state?.pending.length && (
          <div className="rounded-lg border border-indigo-800 bg-indigo-950/60 px-4 py-3 text-sm">
            <p className="mb-2 font-medium text-indigo-200">
              Waiting to join
            </p>
            <ul className="space-y-1.5">
              {state.pending.map((n, i) => (
                <li
                  key={`${n}-${i}`}
                  className="flex items-center justify-between"
                >
                  <span className="text-slate-200">
                    {n}
                    {state.participants.some((p) => p.name === n) && (
                      <span className="ml-2 text-xs text-amber-300">
                        name taken — would join as {n}2
                      </span>
                    )}
                  </span>
                  <span className="flex gap-2">
                    <button
                      onClick={() =>
                        send({ action: 'approve_join', name: n })
                      }
                      className="rounded-md bg-emerald-600 px-3 py-1 text-xs font-semibold text-white hover:bg-emerald-500"
                    >
                      Accept
                    </button>
                    <button
                      onClick={() =>
                        send({ action: 'deny_join', name: n })
                      }
                      className="rounded-md bg-slate-700 px-3 py-1 text-xs font-semibold hover:bg-slate-600"
                    >
                      Decline
                    </button>
                  </span>
                </li>
              ))}
            </ul>
          </div>
        )}

        {/* ticket search — SM only; results broadcast to the whole session */}
        {isSM && (
          <div className="flex gap-2">
            <select
              value=""
              onChange={(e) => {
                setQueryInput(e.target.value)
                search(e.target.value)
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
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  const t = queryInput.trim()
                  // English on Enter means "ask the AI" — JQL runs raw
                  search(t, !looksLikeJQL(t))
                }
              }}
              placeholder='Plain English or JQL — Enter searches either way'
              className="flex-1 rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm outline-none focus:border-indigo-500"
            />
            <button
              onClick={() => search(queryInput.trim())}
              className="rounded-lg bg-slate-700 px-4 py-2 text-sm font-semibold hover:bg-slate-600"
            >
              Search
            </button>
            <button
              onClick={() => search(queryInput.trim(), true)}
              disabled={asking}
              className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold hover:bg-indigo-500 disabled:opacity-40"
              title="Let the AI translate plain English into JQL and run it"
            >
              {asking ? 'Thinking…' : 'Ask AI'}
            </button>
            <VoiceBar
              onText={(t) => search(t, true)}
              onError={flashError}
            />
          </div>
        )}
        {/* what actually ran — shown as a caption, never written back
            into the input (that mangled English sent to Ask AI) */}
        {isSM && !!state?.last_query && (
          <p className="-mt-2 font-mono text-xs text-slate-500">
            ran: {state.last_query}
          </p>
        )}
        </div>

        {/* ticket list — shared across the session; SM clicks to open a round */}
        <div>
          {isSM && !!state?.tickets.length && (
            <div className="mb-2 flex items-center justify-between">
              <span className="text-xs text-slate-500">
                {state.tickets.length} in bucket — searches add more
              </span>
              <button
                onClick={() => send({ action: 'clear' })}
                className="text-xs text-slate-400 hover:text-rose-300"
              >
                Clear bucket
              </button>
            </div>
          )}
          {!state?.tickets.length && (
            <p className="text-sm text-slate-500">
              {state?.last_query
                ? `No tickets matched "${state.last_query}" — try rephrasing or a preset.`
                : isSM
                  ? 'Search your Jira backlog above — results are shared with the whole session.'
                  : 'Waiting for the Scrum Master to search tickets…'}
            </p>
          )}
          <ul className="space-y-2">
            {state?.tickets.map((t) => {
              const r = state.rounds[t.key]
              const isActive = t.key === state.active_ticket
              return (
                <li
                  key={t.key}
                  onClick={() => setPeek(t.key)}
                  title="Click to read the full ticket"
                  className={`flex cursor-pointer items-center justify-between rounded-xl border p-3 ${
                    isActive
                      ? 'border-indigo-600 bg-indigo-950/40'
                      : 'border-slate-800 bg-slate-900 hover:border-slate-600'
                  }`}
                >
                  <div className="flex items-center gap-2">
                    <span className="font-mono text-sm text-indigo-400">
                      {t.key}
                    </span>
                    <span className="rounded bg-slate-800 px-2 py-0.5 text-xs text-slate-300">
                      {t.type}
                    </span>
                    <span className="rounded bg-slate-800 px-2 py-0.5 text-xs text-slate-400">
                      {t.status}
                    </span>
                    {t.story_points != null && (
                      <span className="rounded bg-emerald-900 px-2 py-0.5 text-xs text-emerald-300">
                        {t.story_points} SP
                      </span>
                    )}
                    {isActive && (
                      <span className="rounded bg-amber-900 px-2 py-0.5 text-xs text-amber-300">
                        estimating
                      </span>
                    )}
                    {r?.committed && (
                      <span className="rounded bg-emerald-900 px-2 py-0.5 text-xs text-emerald-300">
                        done — {r.proposed_points} SP
                      </span>
                    )}
                    {r?.closed && !r.committed && (
                      <span className="rounded bg-slate-700 px-2 py-0.5 text-xs text-slate-300">
                        closed
                      </span>
                    )}
                    {r && !r.closed && !isActive && (
                      <span className="rounded bg-slate-700 px-2 py-0.5 text-xs text-slate-300">
                        paused — {r.phase}
                      </span>
                    )}
                  </div>
                  <div className="flex items-center gap-3">
                    <span className="max-w-xs truncate text-sm text-slate-300">
                      {t.summary}
                    </span>
                    {r?.closed ? (
                      <>
                        <button
                          onClick={(e) => {
                            e.stopPropagation()
                            setViewing(t.key)
                          }}
                          className="rounded-lg bg-slate-800 px-3 py-1.5 text-xs hover:bg-slate-700"
                        >
                          View log
                        </button>
                        {/* uncommitted close = parked — SM can reopen it;
                            committed is terminal (estimate is in Jira) */}
                        {!r.committed && isSM && (
                          <button
                            onClick={(e) => {
                              e.stopPropagation()
                              setViewing(null)
                              send({ action: 'pick', key: t.key })
                            }}
                            className="rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-semibold hover:bg-indigo-500"
                          >
                            Reopen
                          </button>
                        )}
                      </>
                    ) : (
                      isSM && (
                        <button
                          onClick={(e) => {
                            e.stopPropagation()
                            setViewing(null)
                            send({ action: 'pick', key: t.key })
                          }}
                          disabled={isActive}
                          className="rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-semibold hover:bg-indigo-500 disabled:opacity-40"
                        >
                          {isActive ? 'Active' : 'Discuss'}
                        </button>
                      )
                    )}
                    {/* SM prunes the bucket — every removal is a two-tap
                        arm→confirm; an open round is closed (unestimated)
                        first, so the confirm says so */}
                    {isSM &&
                      (confirmRemove === t.key ? (
                        <button
                          onClick={(e) => {
                            e.stopPropagation()
                            setConfirmRemove(null)
                            send({ action: 'remove', key: t.key })
                          }}
                          className="rounded bg-rose-900 px-2 py-1 text-xs font-semibold text-rose-200"
                        >
                          {r && !r.closed ? 'close & remove?' : 'remove?'}
                        </button>
                      ) : (
                        <button
                          onClick={(e) => {
                            e.stopPropagation()
                            setConfirmRemove(t.key)
                            // disarm itself — a stale confirm shouldn't
                            // turn a later single tap into a removal
                            setTimeout(() => setConfirmRemove(null), 3000)
                          }}
                          title={
                            r && !r.closed
                              ? 'Remove from bucket — closes its open round first'
                              : 'Remove from bucket'
                          }
                          className="text-slate-500 hover:text-rose-300"
                        >
                          ✕
                        </button>
                      ))}
                  </div>
                </li>
              )
            })}
          </ul>
        </div>

        {/* the round in play — ticket, votes, controls */}
        {round && (
          <div className="space-y-4">
            {viewing && viewing !== activeKey && (
              <p className="flex items-center justify-between rounded-lg border border-indigo-900/60 bg-indigo-950/50 px-4 py-2 text-sm text-indigo-300">
                Viewing {viewing} — a different round is active.
                <button
                  onClick={() => setViewing(null)}
                  className="text-xs font-semibold text-indigo-200 hover:text-white"
                >
                  Back to active round →
                </button>
              </p>
            )}
            {round.closed && (
              <p className="rounded-lg border border-slate-700 bg-slate-900/60 px-4 py-2 text-sm text-slate-400">
                This round is closed
                {round.committed &&
                  ` — committed ${round.proposed_points} SP`}
                . Pick the next ticket to continue.
              </p>
            )}
            {ticket && roundIsActive && (
              <div className="rounded-xl border border-slate-800 bg-slate-900 p-5">
                <h3 className="text-lg font-semibold">
                  {ticket.key} — {ticket.summary}
                </h3>
                {ticket.description && (
                  <p className="mt-2 whitespace-pre-wrap text-sm text-slate-400">
                    {ticket.description}
                  </p>
                )}
              </div>
            )}

            {/* refining — discuss first; the SM reviews field edits and
                opens cards when the talk is done */}
            {roundIsActive && round.phase === 'refining' && (
              <div className="space-y-2">
                <p className="text-sm text-slate-400">
                  Discussing this ticket — field-change requests are
                  captured for review; cards open when the Scrum Master
                  starts estimating.
                </p>
                {isSM && (
                  <div className="flex flex-wrap items-center gap-3">
                    <button
                      onClick={() => {
                        setCommentDraft(round.proposed_comment ?? '')
                        setCommentDraftKey('')
                        setChangeDrafts({})
                        setDroppedIds([])
                        setApplyResult(null)
                        setAnalyzing(true)
                        setReviewOpen(true)
                        send({ action: 'review' })
                      }}
                      className={`rounded-lg px-4 py-2 text-sm font-semibold ${
                        readyForReview
                          ? 'animate-pulse bg-amber-600 text-white hover:bg-amber-500'
                          : 'bg-amber-700/60 text-amber-100 hover:bg-amber-600'
                      }`}
                    >
                      {readyForReview
                        ? 'Ready for review'
                        : 'Review changes'}
                    </button>
                    <button
                      onClick={() => send({ action: 'estimate' })}
                      className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold hover:bg-indigo-500"
                    >
                      Start estimating →
                    </button>
                  </div>
                )}
              </div>
            )}

            {/* vote cards — Scrum Masters facilitate, they don't vote */}
            {roundIsActive && round.phase === 'voting' && !isSM && (
              <div>
                <p className="mb-2 text-sm text-slate-400">
                  {iVoted ? 'Vote cast — waiting on the team' : 'Pick a card'}
                </p>
                <div className="flex flex-wrap gap-3">
                  {FIBONACCI_DECK.map((v) => (
                    <button
                      key={v}
                      onClick={() => send({ action: 'vote', value: v })}
                      className={`h-20 w-14 rounded-xl border text-xl font-bold transition
                        ${
                          round.votes[myName] === v
                            ? 'border-indigo-400 bg-indigo-600'
                            : 'border-slate-700 bg-slate-800 hover:border-indigo-500 hover:bg-slate-700'
                        }`}
                    >
                      {v}
                    </button>
                  ))}
                </div>
              </div>
            )}
            {roundIsActive && round.phase === 'voting' && isSM && (
              <p className="text-sm text-slate-400">
                The team is voting — track progress in the Participants
                panel.
              </p>
            )}

            {/* revealed votes */}
            {revealed && (
              <div className="rounded-xl border border-slate-800 bg-slate-900 p-5">
                <p className="mb-3 text-sm text-slate-400">Votes</p>
                <div className="flex flex-wrap gap-3">
                  {Object.entries(round.votes).map(([voter, v]) => (
                    <div
                      key={voter}
                      className="flex h-20 w-16 flex-col items-center justify-center rounded-xl border border-slate-700 bg-slate-800"
                    >
                      <span className="text-2xl font-bold">{v}</span>
                      <span className="max-w-full truncate px-1 text-xs text-slate-400">
                        {voter}
                      </span>
                    </div>
                  ))}
                </div>
                {round.proposed_points != null && (
                  <p className="mt-3 text-indigo-300">
                    Agent proposes <strong>{round.proposed_points} SP</strong>
                  </p>
                )}
              </div>
            )}

            {/* SM round controls */}
            {roundIsActive && isSM && (
              <div className="flex flex-wrap items-center gap-3">
                {(round.phase === 'revealed' ||
                  round.phase === 'discussion') && (
                  <button
                    onClick={() => send({ action: 'propose' })}
                    className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold hover:bg-indigo-500"
                  >
                    Get proposal
                  </button>
                )}
                {round.phase === 'proposed' && (
                  <>
                    {/* commit preview — click to review/edit everything
                        that will post: points, the drafted comment, and
                        any queued field changes */}
                    <button
                      onClick={() => {
                        setCommentDraft(round.proposed_comment ?? '')
                        setCommentDraftKey(
                          `${round.ticket_key}:${round.proposed_comment ?? ''}`
                        )
                        setChangeDrafts({})
                        setDroppedIds([])
                        setAnalyzing(false)
                        setApplyResult(null)
                        setReviewOpen(true)
                      }}
                      className="w-full rounded-lg border border-emerald-900/60 bg-emerald-950/30 px-3 py-2 text-left text-xs text-slate-300 hover:border-emerald-700"
                    >
                      <span className="font-medium text-emerald-300">
                        Posts to Jira: {round.proposed_points} SP
                      </span>
                      {round.proposed_comment && (
                        <>
                          {' + comment: '}
                          <span className="text-slate-300">
                            {round.proposed_comment}
                          </span>
                        </>
                      )}
                      <span className="mt-1 block text-emerald-400/80">
                        click to review &amp; edit before posting →
                      </span>
                    </button>
                    <button
                      onClick={() =>
                        send({ action: 'approve', text: commentForSend })
                      }
                      className="rounded-lg bg-emerald-600 px-4 py-2 text-sm font-semibold hover:bg-emerald-500"
                    >
                      Approve {round.proposed_points} SP
                    </button>
                    <span className="text-sm text-slate-400">
                      or adjust to
                    </span>
                    {FIBONACCI_DECK.map((v) => (
                      <button
                        key={v}
                        onClick={() =>
                          send({
                            action: 'adjust',
                            value: v,
                            text: commentForSend,
                          })
                        }
                        className="rounded border border-slate-700 px-2 py-1 text-sm hover:border-indigo-500"
                      >
                        {v}
                      </button>
                    ))}
                  </>
                )}
                <button
                  onClick={() => send({ action: 'close' })}
                  className="rounded-lg bg-slate-700 px-4 py-2 text-sm font-semibold hover:bg-slate-600"
                >
                  Close round
                </button>
              </div>
            )}
          </div>
        )}

        {/* participants */}
        <div className="rounded-xl border border-slate-800 bg-slate-900 p-4">
          <p className="mb-2 text-sm text-slate-400">
            Participants ({state?.participants.length ?? 0})
          </p>
          <div className="flex flex-wrap gap-2">
            {state?.participants.map((p) => (
              <span
                key={p.name}
                className={`rounded-full px-3 py-1 text-sm ${
                  p.is_scrum_master
                    ? 'bg-amber-900/60 text-amber-300'
                    : 'bg-slate-800 text-slate-300'
                }`}
              >
                {p.name}
                {p.is_scrum_master && ' (SM)'}
                {p.name === myName && ' ← you'}
                {state?.delegate_offer === p.name && ' (offer pending)'}
                {roundIsActive &&
                  round?.phase === 'voting' &&
                  !p.is_scrum_master &&
                  (p.name in round.votes ? ' ✓' : ' …')}
                {isSM && p.name !== myName && !p.is_scrum_master && (
                  <>
                    <button
                      onClick={() =>
                        send({ action: 'delegate', name: p.name })
                      }
                      title={`Hand ${p.name} the Scrum Master role`}
                      className="ml-1 rounded px-1 text-xs text-slate-500 hover:text-amber-300"
                    >
                      →SM
                    </button>
                    <button
                      onClick={() =>
                        send({ action: 'kick', name: p.name })
                      }
                      title={`Remove ${p.name} from the session`}
                      className="text-xs text-slate-600 hover:text-rose-300"
                    >
                      ✕
                    </button>
                  </>
                )}
              </span>
            ))}
          </div>
        </div>

        {/* session summary — what we've covered so far, plus tickets
            that came in already estimated (no round needed) */}
        {(covered.length > 0 || preSet.length > 0) && (
          <div className="rounded-xl border border-slate-800 bg-slate-900 p-4">
            {/* the stats strip up top carries the counts — this list is
                the per-ticket detail, no need to repeat numbers */}
            <p className="mb-2 text-sm text-slate-400">Session summary</p>
            <ul className="space-y-1 text-sm">
              {covered.map((r) => (
                <li key={r.ticket_key} className="flex items-center gap-2">
                  <span className="font-mono text-indigo-400">
                    {r.ticket_key}
                  </span>
                  {r.committed ? (
                    <span className="text-emerald-300">
                      → {r.proposed_points} SP
                    </span>
                  ) : (
                    <span className="text-slate-500">closed unestimated</span>
                  )}
                </li>
              ))}
              {preSet.map((t) => (
                <li key={t.key} className="flex items-center gap-2">
                  <span className="font-mono text-indigo-400">{t.key}</span>
                  <span className="text-slate-400">
                    {t.story_points} SP — already set
                  </span>
                </li>
              ))}
            </ul>
          </div>
        )}
      </div>

      {/* right column: agent log + chat — sticky so it stays in view
          while the left column scrolls */}
      <div className="flex flex-col self-start rounded-xl border border-slate-800 bg-slate-900 lg:sticky lg:top-6 lg:h-[calc(100vh-6rem)]">
        <div className="flex items-center justify-between border-b border-slate-800 p-3">
          <p className="text-sm font-semibold text-slate-300">
            {round
              ? `${round.ticket_key} — ${round.phase}${
                  round.closed ? ' (closed)' : ''
                }`
              : 'Scrum Master Agent'}
          </p>
          <button
            onClick={() => {
              if (tts) speechSynthesis.cancel()
              setTts(!tts)
            }}
            className={`rounded px-2 py-0.5 text-xs ${
              tts
                ? 'bg-indigo-600 text-white'
                : 'bg-slate-800 text-slate-400 hover:text-slate-200'
            }`}
          >
            voice {tts ? 'on' : 'off'}
          </button>
        </div>

        <div ref={logRef} className="flex-1 space-y-3 overflow-y-auto p-3">
          {(round?.agent_log ?? state?.agent_log ?? []).map((m, i) => {
            // "**name asked:** text\n\nagent reply" -> speaker + agent bubbles
            const q = m.match(
              /^\*\*(.+?) asked:\*\* ([\s\S]*?)\n\n([\s\S]*)$/
            )
            const qOnly = m.match(/^\*\*(.+?) asked:\*\* ([\s\S]*)$/)
            if (!q && qOnly) {
              return (
                <div
                  key={i}
                  className="rounded-lg border border-indigo-900/60 bg-indigo-950/50 p-2 text-sm"
                >
                  <span className="mr-1.5 font-semibold text-indigo-300">
                    {qOnly[1] === myName ? 'You' : qOnly[1]}:
                  </span>
                  <span className="text-slate-200">{qOnly[2]}</span>
                  <span className="mt-1 block text-xs text-slate-500">
                    answered privately
                  </span>
                </div>
              )
            }
            if (q) {
              return (
                <div key={i} className="space-y-1.5">
                  <div className="rounded-lg border border-indigo-900/60 bg-indigo-950/50 p-2 text-sm">
                    <span className="mr-1.5 font-semibold text-indigo-300">
                      {q[1] === myName ? 'You' : q[1]}:
                    </span>
                    <span className="text-slate-200">{q[2]}</span>
                  </div>
                  <div className="whitespace-pre-wrap rounded-lg bg-slate-800/70 p-2 text-sm text-slate-200">
                    {q[3]}
                  </div>
                </div>
              )
            }
            return (
              <div
                key={i}
                className="whitespace-pre-wrap rounded-lg bg-slate-800/70 p-2 text-sm text-slate-200"
              >
                {m}
              </div>
            )
          })}
          {whispers.map((w, i) => {
            // "**You asked:** q\n\nreply" -> styled question + answer
            const pw = w.match(/^\*\*You asked:\*\* ([\s\S]*?)\n\n([\s\S]*)$/)
            return (
              <div
                key={`w${i}`}
                className="space-y-1.5 whitespace-pre-wrap rounded-lg border border-dashed border-violet-700/60 bg-violet-950/40 p-2 text-sm text-violet-200"
              >
                <span className="block text-xs text-violet-400">
                  private — only you see this
                </span>
                {pw ? (
                  <>
                    <span className="block text-violet-300/90">
                      You: {pw[1]}
                    </span>
                    <span className="block">{pw[2]}</span>
                  </>
                ) : (
                  w
                )}
              </div>
            )
          })}
        </div>

        {/* chat — goes to the active round's facilitator, or the session
            log when no round is open */}
        <div className="flex gap-2 border-t border-slate-800 p-3">
          <input
            value={chat}
            onChange={(e) => setChat(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && chat.trim()) {
                send({ action: 'chat', text: chat.trim(), pm })
                setChat('')
              }
            }}
            placeholder={
              roundIsActive
                ? `Chat as ${myName || '…'} — number = vote while voting`
                : `Chat as ${myName || '…'}`
            }
            className="flex-1 rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm outline-none focus:border-indigo-500"
          />
          <label
            title="Private — only you see the reply (or type /pm …)"
            className={`flex items-center gap-1.5 rounded-lg border px-2.5 text-xs ${
              pm
                ? 'border-violet-600 bg-violet-950/60 text-violet-300'
                : 'border-slate-700 text-slate-400 hover:text-slate-200'
            }`}
          >
            <input
              type="checkbox"
              checked={pm}
              onChange={(e) => setPm(e.target.checked)}
              className="accent-violet-500"
            />
            private
          </label>
          <VoiceBar
            onText={(t) => send({ action: 'chat', text: t, pm })}
            onError={flashError}
          />
          <button
            onClick={() => {
              if (chat.trim()) {
                send({ action: 'chat', text: chat.trim(), pm })
                setChat('')
              }
            }}
            className="rounded-lg bg-indigo-600 px-3 py-2 text-sm font-semibold hover:bg-indigo-500"
          >
            Ask
          </button>
        </div>
      </div>

      {/* ticket peek — read-only details for ANY listed ticket; voters
          can pre-read upcoming work while a round runs elsewhere */}
      {peeked && (
        <div
          className="fixed inset-0 z-20 flex items-center justify-center bg-black/60 p-6"
          onClick={() => setPeek(null)}
        >
          <div
            className="max-h-[80vh] w-full max-w-lg space-y-3 overflow-y-auto rounded-xl border border-slate-700 bg-slate-900 p-5"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-start justify-between gap-3">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-mono text-sm text-indigo-400">
                  {peeked.key}
                </span>
                <span className="rounded bg-slate-800 px-2 py-0.5 text-xs text-slate-300">
                  {peeked.type}
                </span>
                <span className="rounded bg-slate-800 px-2 py-0.5 text-xs text-slate-400">
                  {peeked.status}
                </span>
                {peeked.story_points != null && (
                  <span className="rounded bg-emerald-900 px-2 py-0.5 text-xs text-emerald-300">
                    {peeked.story_points} SP
                  </span>
                )}
                {peeked.labels.map((l) => (
                  <span
                    key={l}
                    className="rounded bg-slate-800 px-2 py-0.5 text-xs text-slate-400"
                  >
                    {l}
                  </span>
                ))}
              </div>
              <button
                onClick={() => setPeek(null)}
                className="text-slate-400 hover:text-slate-200"
              >
                ✕
              </button>
            </div>
            {peeked.key === state?.active_ticket && (
              <p className="rounded-lg bg-amber-950/50 px-3 py-1.5 text-xs text-amber-300">
                This is the ticket being estimated right now.
              </p>
            )}
            <h3 className="font-semibold text-slate-100">
              {peeked.summary}
            </h3>
            {peeked.description ? (
              <p className="whitespace-pre-wrap text-sm text-slate-300">
                {peeked.description}
              </p>
            ) : (
              <p className="text-sm italic text-slate-500">
                No description.
              </p>
            )}
            <p className="text-xs text-slate-500">
              {peeked.assignee
                ? `Assignee: ${peeked.assignee}`
                : 'Unassigned'}
              {peeked.reporter ? ` · Reporter: ${peeked.reporter}` : ''}
              {peeked.sprint ? ` · Sprint: ${peeked.sprint}` : ''}
            </p>
            {/* every other field Jira exposes — Acceptance Criteria,
                Priority, per-project customs — labeled by Jira itself.
                ?? guards: a state from an older backend lacks the field
                entirely, and undefined must not crash the render */}
            {Object.entries(peeked.extra ?? {}).length > 0 && (
              <div className="space-y-1.5 border-t border-slate-800 pt-3">
                {Object.entries(peeked.extra ?? {}).map(([name, val]) => (
                  <p key={name} className="text-xs">
                    <span className="font-medium text-slate-400">
                      {name}:
                    </span>{' '}
                    <span className="whitespace-pre-wrap text-slate-300">
                      {val}
                    </span>
                  </p>
                ))}
              </div>
            )}
            {(peeked.links ?? []).length > 0 && (
              <div>
                <p className="mb-1 text-xs font-medium text-slate-400">
                  Linked issues ({(peeked.links ?? []).length})
                </p>
                <ul className="space-y-1.5">
                  {(peeked.links ?? []).map((l) => (
                    <li
                      key={`${l.relation}-${l.key}`}
                      className="flex items-center gap-2 rounded-lg bg-slate-800/70 p-2 text-xs"
                    >
                      <span className="shrink-0 rounded bg-slate-700 px-1.5 py-0.5 text-slate-400">
                        {l.relation}
                      </span>
                      <span className="font-mono text-indigo-400">
                        {l.key}
                      </span>
                      <span className="truncate text-slate-300">
                        {l.summary}
                      </span>
                      <span className="ml-auto shrink-0 text-slate-500">
                        {l.status}
                      </span>
                    </li>
                  ))}
                </ul>
              </div>
            )}
            {peeked.comments.length > 0 && (
              <div>
                <p className="mb-1 text-xs font-medium text-slate-400">
                  Comments ({peeked.comments.length})
                </p>
                <ul className="space-y-1.5">
                  {peeked.comments.map((c, i) => (
                    <li
                      key={i}
                      className="rounded-lg bg-slate-800/70 p-2 text-xs text-slate-300"
                    >
                      {c}
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        </div>
      )}

      {/* commit review — everything about to land in Jira, editable:
          the SM signs off on the real text, not on what the agent meant
          to write */}
      {reviewOpen && (
        <div
          className="fixed inset-0 z-20 flex items-center justify-center bg-black/60 p-6"
          onClick={() => setReviewOpen(false)}
        >
          <div
            className="max-h-[80vh] w-full max-w-lg space-y-4 overflow-y-auto rounded-xl border border-emerald-800 bg-slate-900 p-5"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-start justify-between gap-3">
              <p className="text-sm font-medium text-emerald-300">
                Review before posting to Jira
              </p>
              <button
                onClick={() => setReviewOpen(false)}
                className="text-slate-400 hover:text-slate-200"
              >
                ✕
              </button>
            </div>
            {round && round.phase === 'proposed' && (
              <>
                <div className="text-xs text-slate-400">
                  <span className="font-mono text-indigo-400">
                    {round.ticket_key}
                  </span>
                  {' · '}
                  {round.proposed_points} story points
                </div>
                <div>
                  <p className="mb-1 text-xs font-medium text-slate-400">
                    Comment
                  </p>
                  <textarea
                    value={commentDraft}
                    onChange={(e) => setCommentDraft(e.target.value)}
                    rows={3}
                    className="w-full rounded-lg border border-slate-700 bg-slate-800 p-2 text-xs text-slate-200 focus:border-emerald-600 focus:outline-none"
                  />
                </div>
              </>
            )}
            {analyzing ? (
              <p className="text-xs text-amber-300">
                Analyzing the discussion…
              </p>
            ) : (
              (state?.proposed_changes ?? []).filter(
                (c) => !droppedIds.includes(c.id)
              ).length === 0 && !applyResult && (
                <p className="text-xs text-slate-500">
                  No field changes detected in the discussion.
                </p>
              )
            )}
            {(state?.proposed_changes ?? [])
              .filter((c) => !droppedIds.includes(c.id))
              .length > 0 && (
              <div className="space-y-2">
                <p className="text-xs font-medium text-amber-300">
                  Field changes — edit freely, ✕ drops a row
                </p>
                {(state?.proposed_changes ?? [])
                  .filter((c) => !droppedIds.includes(c.id))
                  .map((c) => (
                    <div
                      key={c.id}
                      className="rounded-lg bg-slate-800/70 p-2"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-mono text-xs text-indigo-400">
                          {c.ticket_key} · {c.field}
                        </span>
                        <button
                          onClick={() =>
                            setDroppedIds([...droppedIds, c.id])
                          }
                          title="Drop this change"
                          className="text-slate-500 hover:text-red-400"
                        >
                          ✕
                        </button>
                      </div>
                      {c.reason && (
                        <p className="mt-1 text-xs text-slate-500">
                          {c.reason}
                        </p>
                      )}
                      <textarea
                        value={changeDrafts[c.id] ?? c.value}
                        onChange={(e) =>
                          setChangeDrafts({
                            ...changeDrafts,
                            [c.id]: e.target.value,
                          })
                        }
                        rows={2}
                        className="mt-1 w-full rounded-md border border-slate-700 bg-slate-900 p-1.5 text-xs text-slate-200 focus:border-amber-600 focus:outline-none"
                      />
                    </div>
                  ))}
                <button
                  onClick={() => {
                    const values: Record<string, string> = {}
                    for (const c of state?.proposed_changes ?? []) {
                      if (droppedIds.includes(c.id)) continue
                      const v = (changeDrafts[c.id] ?? c.value).trim()
                      if (v) values[c.id] = v
                    }
                    send({
                      action: 'submit_changes',
                      values,
                      dropped: droppedIds,
                    })
                  }}
                  className="w-full rounded-lg bg-emerald-600 px-4 py-2 text-sm font-semibold text-white hover:bg-emerald-500"
                >
                  Submit changes
                </button>
              </div>
            )}
            {applyResult && (
              <p className="rounded-lg bg-emerald-950/50 px-3 py-2 text-xs text-emerald-300">
                {applyResult}
              </p>
            )}
            {round && round.phase === 'proposed' && (
              <p className="text-xs text-slate-500">
                Close this and use Approve {round.proposed_points} SP
                below — your edited comment posts with it.
              </p>
            )}
          </div>
        </div>
      )}
    </div>
  )
}
