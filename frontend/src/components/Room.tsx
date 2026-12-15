// Copyright (C) 2026 PokerPilot contributors
// SPDX-License-Identifier: AGPL-3.0-only
import { useEffect, useRef, useState } from 'react'
import type { RoundState, ServerMessage, SessionState, Ticket } from '../types'
import { FIBONACCI_DECK } from '../types'
import { getTicket } from '../api'
import { useAgentVoice } from '../hooks/useAgentVoice'
import {
  AGENT,
  commentDraftKey,
  farewellHeadline,
  sessionStats,
  sessionSuperlatives,
  wrapUpMarkdown,
} from '../lib/session'
import SessionHeader from './SessionHeader'
import TicketList from './TicketList'
import RoundPanel from './RoundPanel'
import ParticipantsPanel from './ParticipantsPanel'
import SessionSummary from './SessionSummary'
import ChatPanel from './ChatPanel'
import PeekModal from './PeekModal'
import ReviewModal from './ReviewModal'
import SessionComplete from './SessionComplete'
import FloatingBackdrop from './FloatingBackdrop'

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
  // SM ended the room — the wrap-up screen replaces the whole room;
  // names = everyone who took part during its life, message = the
  // facilitator's farewell grounded in what the session actually did
  const [ended, setEnded] = useState<{
    names: string[]
    message: string | null
  } | null>(null)
  // join cue — toast (+ roster-chip pulse on admission) when someone
  // arrives. Detected by diffing roster AND pending list across state
  // broadcasts, so no server change; the FIRST snapshot is the baseline
  // (joining mid-session doesn't toast everyone already there/waiting)
  const [joinCue, setJoinCue] = useState<{
    text: string
    names: string[] // admitted names — drives the roster-chip pulse
    key: number
  } | null>(null)
  const seenRosterRef = useRef<Set<string> | null>(null)
  const seenPendingRef = useRef<Set<string> | null>(null)
  const [whispers, setWhispers] = useState<string[]>([])
  const [tts, setTts] = useState(false)
  const [copied, setCopied] = useState(false)
  const [queryInput, setQueryInput] = useState('')
  const [asking, setAsking] = useState(false)
  // SM's private staging — search hits live here until "+ Add" promotes
  // one into the shared bucket; null = no search run yet / dismissed
  const [results, setResults] = useState<Ticket[] | null>(null)
  // a closed round the user opened to inspect its log (active round wins)
  const [viewing, setViewing] = useState<string | null>(null)
  // a ticket being browsed (read-only peek) — any participant can
  // pre-read upcoming tickets without disturbing the active round
  const [peek, setPeek] = useState<string | null>(null)
  // commit-review modal — the SM reads/edits everything before it posts.
  // commentDraftKey ties the edited comment to the proposal it was
  // written for — without it a stale draft from round A would post
  // verbatim onto round B's ticket
  const [reviewOpen, setReviewOpen] = useState(false)
  const [commentDraft, setCommentDraft] = useState('')
  const [commentKey, setCommentKey] = useState('')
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
  // the socket's 4405 close arrives after the session_ended event —
  // the ref tells onclose the celebration already won, so it must not
  // stomp it with the dead-session screen
  const endedRef = useRef(false)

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
          // denials clear the review modal's spinner too — a refused
          // "review" must not leave it analyzing forever
          setAnalyzing(false)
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
        // search hits are a private staging list for the SM — they land
        // here, not in state.tickets, until "+ Add" promotes one
        if (msg.event === 'search_results') {
          setAsking(false)
          setResults(msg.tickets ?? [])
        }
        // SM ended the room — the wrap-up carries the attendance list;
        // the socket's 4405 close lands right after this
        if (msg.event === 'session_ended') {
          endedRef.current = true
          setEnded({
            names: msg.names ?? [],
            message: msg.message ?? null,
          })
        }
        if (msg.state) {
          const me = joinRef.current?.name
          const roster = new Set(
            msg.state.participants.map((p) => p.name)
          )
          const seen = seenRosterRef.current
          if (seen === null) {
            seenRosterRef.current = roster // first snapshot = baseline
            seenPendingRef.current = new Set(msg.state.pending)
          } else {
            const fresh = msg.state.participants.filter(
              (p) => !seen.has(p.name) && p.name !== me
            )
            const seenPend = seenPendingRef.current ?? new Set<string>()
            // knocking — a new pending name toasts ONLY for the SM, the
            // one who can let them in; voters don't hear the door.
            // Role read from THIS broadcast — not render state, which
            // lags a mid-session hand-off by one update
            const iAmSM = msg.state.participants.some(
              (p) => p.name === me && p.is_scrum_master
            )
            const knocks = iAmSM
              ? msg.state.pending.filter((n) => !seenPend.has(n))
              : []
            // one cue per broadcast — a join and a knock landing in
            // the same update merge instead of overwriting each other
            const lines = [
              fresh.length
                ? `${fresh.map((p) => p.name).join(', ')} joined`
                : '',
              knocks.length ? `${knocks.join(', ')} wants to join` : '',
            ].filter(Boolean)
            if (lines.length) {
              setJoinCue({
                text: lines.join(' · '),
                names: fresh.map((p) => p.name),
                key: Date.now(),
              })
            }
            seenRosterRef.current = roster
            seenPendingRef.current = new Set(msg.state.pending)
          }
          setState(msg.state)
          setAsking(false)
        }
      }
      // backend closes 4404 for unknown session ids — e.g. a stale invite
      // link. Anything else is a dropped connection worth retrying.
      ws.onclose = (e) => {
        setAsking(false)
        // anything sent on the dying socket lost its response with it —
        // don't leave the review modal analyzing into the reconnect
        setAnalyzing(false)
        if (closedByUs) return
        // a STALE socket's close (StrictMode remount, superseded retry)
        // must not clear a newer live connection's ref — guard by
        // identity, and skip retrying when a newer socket already won
        if (wsRef.current === ws) wsRef.current = null
        else if (wsRef.current) return
        if (e.code === 4404 || e.code === 4403 || e.code === 4405 || e.code === 4429 || e.code === 4431) {
          sessionStorage.removeItem(`pokerpilot.join.${sessionId}`)
          joinRef.current = null
          // the session_ended event already put the celebration up —
          // a 4405 close then just seals it; only the never-admitted
          // (late joiner on a finished room) need the dead screen
          if (e.code === 4405 && endedRef.current) return
          setWsDead(true)
          setDeadMsg(
            e.code === 4403
              ? 'You were removed from the session by the Scrum Master.'
              : e.code === 4405
                ? 'This session has ended — thanks for playing!'
                : e.code === 4429
                  ? 'This session is full right now — ask your Scrum Master.'
                  : e.code === 4431
                    ? 'The service is at capacity right now — try again in a few minutes.'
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
    round && commentDraft.trim() && commentKey === commentDraftKey(round)
      ? commentDraft.trim()
      : undefined

  // voice output lives in hooks/useAgentVoice + ../voice — delete to remove
  useAgentVoice(tts, round?.agent_log ?? state?.agent_log, whispers)

  // failsafe — a request whose response never arrives (backend restart
  // mid-flight, hung model call, a restore that doesn't know about the
  // ask) must not spin forever; surface it and let the SM retry
  useEffect(() => {
    if (!asking && !analyzing) return
    const t = window.setTimeout(() => {
      setAsking(false)
      setAnalyzing(false)
      flashError('No response from the Pilot — try again.')
    }, 90_000)
    return () => window.clearTimeout(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [asking, analyzing])

  const send = (payload: object) => {
    const ws = wsRef.current
    if (ws?.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify(payload))
      return
    }
    // dead socket — never leave a spinner running on a send that
    // went nowhere; the reconnect loop is already working
    setAsking(false)
    setAnalyzing(false)
    flashError('Not connected — retry in a moment.')
  }

  // keyboard shortcuts (PP-43): digits vote the card at that deck
  // position (1→1, 2→2, … 7→21 — positional, the hint badge on each
  // card shows its key); R = the SM's advance-round action. Cards
  // reveal automatically here, so "reveal" has no action to bind —
  // propose is what moves a revealed round forward.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.ctrlKey || e.metaKey || e.altKey || e.repeat) return
      const el = e.target as HTMLElement | null
      if (
        el &&
        (el.tagName === 'INPUT' ||
          el.tagName === 'TEXTAREA' ||
          el.tagName === 'SELECT' ||
          el.isContentEditable)
      )
        return
      if (!joined || ended) return
      if (e.key === 'Escape') {
        if (peek) setPeek(null)
        if (reviewOpen) setReviewOpen(false)
        return
      }
      if (peek || reviewOpen) return // modals own the keys
      const n = Number(e.key)
      if (
        n >= 1 &&
        n <= FIBONACCI_DECK.length &&
        roundIsActive &&
        round?.phase === 'voting' &&
        !isSM
      ) {
        send({ action: 'vote', value: FIBONACCI_DECK[n - 1] })
        return
      }
      if (
        (e.key === 'r' || e.key === 'R') &&
        isSM &&
        roundIsActive &&
        (round?.phase === 'revealed' || round?.phase === 'discussion')
      ) {
        send({ action: 'propose' })
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }) // re-bound each render — reads the freshest phase/role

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

  // open the commit-review modal — `analyze` runs the discussion
  // through the extraction pass first (the "review" action); a bare
  // open just shows what's already queued
  const openReview = (analyze = false) => {
    setCommentDraft(round?.proposed_comment ?? '')
    setCommentKey(analyze ? '' : commentDraftKey(round))
    setChangeDrafts({})
    setDroppedIds([])
    setApplyResult(null)
    setAnalyzing(analyze)
    setReviewOpen(true)
    if (analyze) send({ action: 'review' })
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
  const stats = state ? sessionStats(state) : null

  // the wrap-up replaces everything — whoever saw the session_ended
  // event lands here; late joiners get the dead-session screen instead
  if (ended) {
    return (
      <SessionComplete
        headline={farewellHeadline(sessionId)}
        names={ended.names}
        message={ended.message}
        stats={stats}
        recap={
          state
            ? wrapUpMarkdown(
                sessionId,
                state,
                ended.names,
                ended.message
              )
            : null
        }
        superlatives={state ? sessionSuperlatives(state) : []}
        onLeave={() => {
          sessionStorage.removeItem(`pokerpilot.join.${sessionId}`)
          joinRef.current = null
          onLeave()
        }}
      />
    )
  }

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
      <div className="relative mx-auto max-w-md px-6 py-24">
        {/* same brand backdrop as the home page — the invite link is
            often a teammate's first sight of the product */}
        <FloatingBackdrop />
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
      {/* join toast — slides up, holds ~2.5s, fades; the key remounts
          it per arrival so back-to-back joins each get their beat */}
      {joinCue && (
        <div
          key={joinCue.key}
          className="pointer-events-none fixed bottom-6 left-1/2 z-40 -translate-x-1/2 animate-[pp-toast_3s_ease-in-out_forwards] rounded-full border border-indigo-700/60 bg-slate-900/95 px-4 py-1.5 text-sm text-indigo-200 shadow-lg shadow-indigo-950/40"
          onAnimationEnd={() => setJoinCue(null)}
        >
          <style>{`@keyframes pp-toast {
            0% { opacity: 0; transform: translate(-50%, 8px); }
            10%, 80% { opacity: 1; transform: translate(-50%, 0); }
            100% { opacity: 0; transform: translate(-50%, -6px); }
          }`}</style>
          {joinCue.text}
        </div>
      )}
      {/* left column: search, tickets, active round, participants, summary */}
      <div className="space-y-6 lg:col-span-2">
        <SessionHeader
          sessionId={sessionId}
          myName={myName}
          isSM={isSM}
          state={state}
          stats={stats}
          error={error}
          copied={copied}
          onCopyInvite={copyInvite}
          onLeave={() => {
            sessionStorage.removeItem(`pokerpilot.join.${sessionId}`)
            joinRef.current = null
            onLeave()
          }}
          send={send}
          onOpenReview={() => openReview()}
          queryInput={queryInput}
          setQueryInput={setQueryInput}
          asking={asking}
          onSearch={search}
          onError={flashError}
          results={results}
          onClearResults={() => setResults(null)}
        />

        {/* ticket list — shared across the session; SM clicks to open a round */}
        <TicketList
          state={state}
          isSM={isSM}
          onPeek={setPeek}
          onViewLog={setViewing}
          onPick={(key) => {
            setViewing(null)
            send({ action: 'pick', key })
          }}
          send={send}
        />

        {/* the round in play — ticket, votes, controls */}
        {round && (
          <RoundPanel
            round={round}
            ticket={ticket}
            viewing={viewing}
            activeKey={activeKey}
            roundIsActive={roundIsActive}
            isSM={isSM}
            myName={myName}
            readyForReview={!!readyForReview}
            commentForSend={commentForSend}
            onBackToActive={() => setViewing(null)}
            onOpenReview={openReview}
            send={send}
          />
        )}

        <ParticipantsPanel
          state={state}
          isSM={isSM}
          myName={myName}
          round={round}
          roundIsActive={roundIsActive}
          freshNames={joinCue?.names ?? []}
          send={send}
        />

        <SessionSummary
          covered={stats?.covered ?? []}
          preSet={stats?.preSet ?? []}
        />
      </div>

      {/* right column: agent log + chat — sticky so it stays in view
          while the left column scrolls */}
      <ChatPanel
        title={
          round
            ? `${round.ticket_key} — ${round.phase}${
                round.closed ? ' (closed)' : ''
              }`
            : `${AGENT.emoji} ${AGENT.name} — AI facilitator`
        }
        agentLog={round?.agent_log ?? state?.agent_log ?? []}
        whispers={whispers}
        myName={myName}
        tts={tts}
        onToggleTts={() => {
          if (tts) speechSynthesis.cancel()
          setTts(!tts)
        }}
        chat={chat}
        setChat={setChat}
        pm={pm}
        setPm={setPm}
        roundIsActive={roundIsActive}
        send={send}
        onError={flashError}
      />

      {peeked && (
        <PeekModal
          ticket={peeked}
          isActive={peeked.key === state?.active_ticket}
          onClose={() => setPeek(null)}
        />
      )}

      {reviewOpen && (
        <ReviewModal
          round={round}
          changes={state?.proposed_changes ?? []}
          analyzing={analyzing}
          applyResult={applyResult}
          commentDraft={commentDraft}
          setCommentDraft={setCommentDraft}
          changeDrafts={changeDrafts}
          setChangeDrafts={setChangeDrafts}
          droppedIds={droppedIds}
          setDroppedIds={setDroppedIds}
          send={send}
          onClose={() => {
            setReviewOpen(false)
            // dismissing mid-analysis abandons the wait — else the
            // failsafe fires a stale "no response" toast later on
            setAnalyzing(false)
          }}
        />
      )}
    </div>
  )
}
