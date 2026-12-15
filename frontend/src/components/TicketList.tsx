// Copyright (C) 2026 PokerPilot contributors
// SPDX-License-Identifier: AGPL-3.0-only
import { useState } from 'react'
import type { SessionState } from '../types'
import type { Send } from '../lib/session'

export default function TicketList({
  state,
  isSM,
  onPeek,
  onViewLog,
  onPick,
  send,
}: {
  state: SessionState | null
  isSM: boolean
  onPeek: (key: string) => void
  onViewLog: (key: string) => void
  onPick: (key: string) => void
  send: Send
}) {
  // two-tap confirm for removing a ticket whose round is still open —
  // a stray click shouldn't kill a live estimation
  const [confirmRemove, setConfirmRemove] = useState<string | null>(null)
  // emptying the whole agenda is one slip away from annoying — same
  // arm→confirm→disarm pattern as per-ticket remove
  const [confirmClear, setConfirmClear] = useState(false)
  // "Create new Jira ticket" — work discovered mid-refinement gets
  // filed to Jira straight from the session; it lands in the bucket
  // below so it can be picked and estimated in this meeting
  const [showNew, setShowNew] = useState(false)
  const [newSummary, setNewSummary] = useState('')
  const [newType, setNewType] = useState('Task')
  const [newDesc, setNewDesc] = useState('')

  const createTicket = () => {
    const s = newSummary.trim()
    if (!s) return
    send({
      action: 'create_ticket',
      values: {
        summary: s,
        description: newDesc.trim(),
        issue_type: newType,
      },
    })
    setNewSummary('')
    setNewDesc('')
    setNewType('Task')
    setShowNew(false)
  }

  return (
    <div>
      {isSM && !!state?.tickets.length && (
        <div className="mb-2 flex items-center justify-between">
          <span className="text-xs text-slate-500">
            {state.tickets.length} in bucket — staged for discussion
          </span>
          {confirmClear ? (
            <button
              onClick={() => {
                setConfirmClear(false)
                send({ action: 'clear' })
              }}
              className="rounded bg-rose-900 px-2 py-0.5 text-xs font-semibold text-rose-200"
            >
              Clear {state.tickets.length} ticket
              {state.tickets.length === 1 ? '' : 's'}?
            </button>
          ) : (
            <button
              onClick={() => {
                setConfirmClear(true)
                setTimeout(() => setConfirmClear(false), 3000)
              }}
              className="text-xs text-slate-400 hover:text-rose-300"
            >
              Clear bucket
            </button>
          )}
        </div>
      )}
      {!state?.tickets.length && (
        <p className="text-sm text-slate-500">
          {isSM
            ? 'Search Jira above, then add results to the bucket — or file a new ticket below.'
            : 'Waiting for the Scrum Master to stage tickets…'}
        </p>
      )}
      <ul className="space-y-2">
        {state?.tickets.map((t) => {
          const r = state.rounds[t.key]
          const isActive = t.key === state.active_ticket
          return (
            <li
              key={t.key}
              onClick={() => onPeek(t.key)}
              title="Click to read the full ticket"
              className={`flex cursor-pointer items-center justify-between rounded-xl border p-3 ${
                isActive
                  ? 'border-indigo-600 bg-indigo-950/40'
                  : 'border-slate-800 bg-slate-900 hover:border-slate-600'
              }`}
            >
              {/* badges wrap on narrow screens — key+type+status+SP+
                  phase can total ~320px, wider than a phone */}
              <div className="flex min-w-0 flex-wrap items-center gap-2">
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
              <div className="flex min-w-0 items-center gap-3">
                {/* min-w-0 — flex children can't shrink below content
                    width without it, so the title would push the row's
                    buttons off-screen instead of truncating */}
                <span className="min-w-0 max-w-xs truncate text-sm text-slate-300">
                  {t.summary}
                </span>
                {r?.closed ? (
                  <>
                    <button
                      onClick={(e) => {
                        e.stopPropagation()
                        onViewLog(t.key)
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
                          onPick(t.key)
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
                        onPick(t.key)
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
      {/* "Create new Jira ticket" — a quiet text link under the list;
          the SM files discovered work straight into Jira and the bucket */}
      {isSM && (
        <p className="mt-2 text-right">
          <button
            onClick={() => setShowNew((v) => !v)}
            className="text-xs font-medium text-emerald-400 hover:text-emerald-300 hover:underline"
          >
            + Create new Jira ticket
          </button>
        </p>
      )}
      {isSM && showNew && (
        <div className="mt-2 space-y-2 rounded-lg border border-emerald-800 bg-emerald-950/40 p-3">
          <div className="flex gap-2">
            <input
              autoFocus
              value={newSummary}
              onChange={(e) => setNewSummary(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && createTicket()}
              maxLength={255}
              placeholder="Summary — e.g. Spike: evaluate Redis for sessions"
              className="flex-1 rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm outline-none focus:border-emerald-500"
            />
            <select
              value={newType}
              onChange={(e) => setNewType(e.target.value)}
              className="rounded-lg border border-slate-700 bg-slate-950 px-2 py-2 text-sm text-slate-300"
            >
              <option>Task</option>
              <option>Story</option>
              <option>Bug</option>
            </select>
          </div>
          <textarea
            value={newDesc}
            onChange={(e) => setNewDesc(e.target.value)}
            rows={2}
            placeholder="Description (optional) — acceptance criteria, context…"
            className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm outline-none focus:border-emerald-500"
          />
          <div className="flex gap-2">
            <button
              onClick={createTicket}
              disabled={!newSummary.trim()}
              className="flex-1 rounded-lg bg-emerald-600 px-4 py-2 text-sm font-semibold text-white hover:bg-emerald-500 disabled:opacity-40"
            >
              Create in Jira
            </button>
            <button
              onClick={() => setShowNew(false)}
              className="rounded-lg bg-slate-700 px-4 py-2 text-sm hover:bg-slate-600"
            >
              Cancel
            </button>
          </div>
        </div>
      )}
    </div>
  )
}
