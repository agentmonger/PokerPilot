// Copyright (C) 2026 PokerPilot contributors
// SPDX-License-Identifier: AGPL-3.0-only
import { useState } from 'react'
import { QRCodeSVG } from 'qrcode.react'
import type { SessionState, Ticket } from '../types'
import { looksLikeJQL } from '../lib/jql'
import type { Send, SessionStats } from '../lib/session'
import VoiceBar from './VoiceBar'
import EndSessionModal from './EndSessionModal'

// preset JQL for the in-session search — '' = the configured default
const PRESETS: { label: string; jql: string }[] = [
  { label: 'Project backlog', jql: '' },
  { label: 'Unestimated', jql: '"Story point estimate" IS EMPTY' },
  { label: 'Current sprint', jql: 'sprint in openSprints()' },
  { label: 'To Do / Backlog', jql: 'status in ("To Do", Backlog)' },
  { label: 'Assigned to me', jql: 'assignee = currentUser()' },
  { label: 'Stories only', jql: 'issuetype = Story' },
]

export default function SessionHeader({
  sessionId,
  myName,
  isSM,
  state,
  stats,
  error,
  copied,
  onCopyInvite,
  onLeave,
  send,
  onOpenReview,
  queryInput,
  setQueryInput,
  asking,
  onSearch,
  onError,
  results,
  onClearResults,
}: {
  sessionId: string
  myName: string
  isSM: boolean
  state: SessionState | null
  stats: SessionStats | null
  error: string | null
  copied: boolean
  onCopyInvite: () => void
  onLeave: () => void
  send: Send
  onOpenReview: () => void
  queryInput: string
  setQueryInput: (v: string) => void
  asking: boolean
  onSearch: (text: string, ask?: boolean) => void
  onError: (m: string) => void
  results: Ticket[] | null
  onClearResults: () => void
}) {
  // the AI path with nothing to translate is meaningless — the
  // backend would silently drop it; flash the box instead. Empty
  // Search stays: '' is the "Project backlog" preset (default JQL)
  const [queryNeeded, setQueryNeeded] = useState(false)
  const doSearch = (text: string, ask = false) => {
    const t = text.trim()
    if (!t && ask) {
      setQueryNeeded(true)
      window.setTimeout(() => setQueryNeeded(false), 1600)
      return
    }
    onSearch(t, ask)
  }
  // ending the room closes it for EVERYONE — a modal stops the
  // click-and-go SM and spells out what wraps before it's gone
  const [showEnd, setShowEnd] = useState(false)
  // QR popover — voters on phones scan instead of typing a link
  const [showQr, setShowQr] = useState(false)

  // sticky toolbar — session header, stats, banners and the SM's
  // search stay pinned while the bucket scrolls beneath them
  return (
    <div className="sticky top-0 z-10 space-y-4 bg-slate-950/95 pb-4 backdrop-blur-sm">
      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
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
          <div className="relative flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 py-1 pl-3 pr-1">
            <span className="text-xs font-medium text-slate-400">
              Invite:
            </span>
            {/* the URL field is desktop affordance — on a phone nobody
                reads it; Copy + QR are the mobile invite paths */}
            <input
              readOnly
              value={window.location.href}
              onFocus={(e) => e.target.select()}
              className="hidden w-56 bg-transparent font-mono text-xs text-indigo-300 outline-none sm:inline-block"
            />
            <button
              onClick={onCopyInvite}
              title="Copy a link that drops teammates straight into this session"
              className={`rounded-md px-2.5 py-1 text-xs font-medium text-white ${
                copied
                  ? 'bg-emerald-600'
                  : 'bg-indigo-600 hover:bg-indigo-500'
              }`}
            >
              {copied ? 'Copied!' : 'Copy'}
            </button>
            <button
              onClick={() => setShowQr(!showQr)}
              title="QR code — voters on phones scan to join"
              className={`rounded-md px-2 py-1 text-xs font-medium ${
                showQr
                  ? 'bg-emerald-600 text-white'
                  : 'bg-slate-700 text-slate-300 hover:bg-slate-600'
              }`}
            >
              QR
            </button>
            {showQr && (
              <div className="absolute right-0 top-full z-20 mt-2 rounded-xl border border-slate-700 bg-slate-900 p-4 shadow-xl">
                <div className="rounded-lg bg-white p-2">
                  <QRCodeSVG
                    value={window.location.href}
                    size={160}
                    level="M"
                  />
                </div>
                <p className="mt-2 text-center text-xs text-slate-400">
                  Scan to join this session
                </p>
              </div>
            )}
          </div>
          <button
            onClick={onLeave}
            className="text-sm text-slate-400 hover:text-slate-200"
          >
            ← Leave
          </button>
          {isSM && (
            <button
              onClick={() => setShowEnd(true)}
              title="End the session for everyone — shows the wrap-up"
              className="text-sm text-rose-400/80 hover:text-rose-300"
            >
              End session
            </button>
          )}
        </div>
      </div>

      {showEnd && (
        <EndSessionModal
          participants={state?.participants.length ?? 0}
          stats={stats}
          onConfirm={(note, postJira) => {
            setShowEnd(false)
            send({
              action: 'end_session',
              text: note || undefined,
              // key omitted unless posting — backend default false
              // covers it and the payload stays clean
              ...(postJira ? { post_jira: true } : {}),
            })
          }}
          onClose={() => setShowEnd(false)}
        />
      )}

      {/* session stats — compact headline: people, bucket, progress */}
      {state && stats && (
        <p className="-mt-3 text-xs text-slate-500">
          {stats.smCount > 0 ? `${stats.smCount} SM + ` : ''}
          {stats.devCount} dev{stats.devCount === 1 ? '' : 's'} ·{' '}
          {state.tickets.length} in bucket · {stats.covered.length}{' '}
          covered · {stats.totalSP} SP committed
          {stats.preSetSP > 0 && ` · ${stats.preSetSP} SP already set`}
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
      {!!state &&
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
              onClick={onOpenReview}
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

      {/* ticket search — SM only; results stage privately here and
          join the session's bucket only via "+ Add" on each row */}
      {isSM && (
        <div className="flex flex-wrap gap-2">
          <select
            value=""
            onChange={(e) => setQueryInput(e.target.value)}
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
                doSearch(t, !looksLikeJQL(t))
              }
            }}
            placeholder='Plain English or JQL — Enter searches either way'
            className={`flex-1 rounded-lg border bg-slate-950 px-3 py-2 text-sm outline-none focus:border-indigo-500 ${
              queryNeeded
                ? 'border-rose-500 ring-2 ring-rose-500/50'
                : 'border-slate-700'
            }`}
          />
          <button
            onClick={() => doSearch(queryInput)}
            className="rounded-lg bg-slate-700 px-4 py-2 text-sm font-semibold hover:bg-slate-600"
          >
            Search
          </button>
          <button
            onClick={() => doSearch(queryInput, true)}
            disabled={asking}
            className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold hover:bg-indigo-500 disabled:opacity-40"
            title="Let the AI translate plain English into JQL and run it"
          >
            {asking ? 'Thinking…' : 'Ask AI'}
          </button>
          <VoiceBar onText={(t) => onSearch(t, true)} onError={onError} />
        </div>
      )}
      {/* what actually ran — a caption, never auto-written into the
          input (that would mangle the English sent to Ask AI); click
          to load it for editing — Enter then runs it as raw JQL */}
      {isSM && !!state?.last_query && (
        <button
          onClick={() => setQueryInput(state?.last_query ?? '')}
          title="Load this JQL into the search box to tweak it"
          className="-mt-2 block font-mono text-xs text-slate-500 hover:text-indigo-300"
        >
          ran: {state.last_query}
        </button>
      )}

      {/* staging list — SM-only scratch space between "search Jira" and
          "this is on today's agenda"; a row joins the shared bucket
          only when the SM adds it, so probing queries stay private */}
      {isSM && results !== null && (
        <div className="rounded-lg border border-slate-700 bg-slate-900/60 p-2">
          <div className="mb-1 flex items-center justify-between px-1">
            <span className="text-xs font-medium text-slate-400">
              Search results — pick what goes to the bucket
            </span>
            <button
              onClick={onClearResults}
              className="text-xs text-slate-500 hover:text-slate-300"
              title="Dismiss this staging list (tickets already added stay)"
            >
              Clear
            </button>
          </div>
          {results.length === 0 ? (
            <p className="px-1 pb-1 text-xs text-slate-500">
              {/* the Search button wraps plain words in summary ~ — a
                  miss there is natural language sent down the literal
                  path, not a dead end: offer the Ask AI translate */}
              {/^summary\s*~/i.test(state?.last_query ?? '') &&
              !looksLikeJQL(queryInput) ? (
                <>
                  No tickets matched — that ran as a literal summary
                  search.{' '}
                  <button
                    onClick={() => doSearch(queryInput, true)}
                    disabled={asking}
                    className="font-semibold text-indigo-300 hover:text-indigo-200 disabled:opacity-40"
                  >
                    Ask AI
                  </button>{' '}
                  understands plain English.
                </>
              ) : (
                'No tickets matched — try rephrasing or a preset.'
              )}
            </p>
          ) : (
            <ul className="max-h-60 space-y-1 overflow-y-auto">
              {results.map((t) => {
                const inBucket = !!state?.tickets.some(
                  (x) => x.key === t.key
                )
                return (
                  <li
                    key={t.key}
                    className="flex items-center gap-2 rounded-lg px-2 py-1.5 text-sm hover:bg-slate-800/60"
                  >
                    <span className="shrink-0 font-mono text-xs text-indigo-300">
                      {t.key}
                    </span>
                    <span className="min-w-0 flex-1 truncate text-slate-200">
                      {t.summary}
                    </span>
                    {inBucket ? (
                      <span className="shrink-0 text-xs text-emerald-400">
                        ✓ In bucket
                      </span>
                    ) : (
                      <button
                        onClick={() =>
                          send({ action: 'add_ticket', key: t.key })
                        }
                        className="shrink-0 rounded bg-indigo-600/80 px-2 py-0.5 text-xs font-semibold hover:bg-indigo-500"
                      >
                        + Add
                      </button>
                    )}
                  </li>
                )
              })}
            </ul>
          )}
        </div>
      )}
    </div>
  )
}
