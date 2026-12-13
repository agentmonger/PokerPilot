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

  return (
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
              onClick={() => onPeek(t.key)}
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
    </div>
  )
}
