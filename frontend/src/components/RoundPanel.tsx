// Copyright (C) 2026 PokerPilot contributors
// SPDX-License-Identifier: AGPL-3.0-only
import { useEffect, useState } from 'react'
import type { RoundState, Ticket } from '../types'
import { FIBONACCI_DECK } from '../types'
import type { Send } from '../lib/session'

// the server sends a deadline ONCE; every client counts down its own
// clock — no per-second pushes, just a local tick
function TimerChip({ endsAt }: { endsAt: number }) {
  const [left, setLeft] = useState(() =>
    Math.ceil(endsAt - Date.now() / 1000)
  )
  useEffect(() => {
    const id = setInterval(
      () => setLeft(Math.ceil(endsAt - Date.now() / 1000)),
      1000
    )
    return () => clearInterval(id)
  }, [endsAt])
  const m = Math.max(0, Math.floor(left / 60))
  const s = Math.max(0, left % 60)
  return (
    <span
      className={`font-mono text-xs font-semibold ${
        left <= 30 ? 'text-rose-300' : 'text-slate-400'
      }`}
    >
      ⏱ {m}:{String(s).padStart(2, '0')}
    </span>
  )
}

export default function RoundPanel({
  round,
  ticket,
  viewing,
  activeKey,
  roundIsActive,
  isSM,
  myName,
  readyForReview,
  commentForSend,
  onBackToActive,
  onOpenReview,
  send,
}: {
  round: RoundState
  ticket: Ticket | null
  viewing: string | null
  activeKey: string | null
  roundIsActive: boolean
  isSM: boolean
  myName: string
  readyForReview: boolean
  commentForSend: string | undefined
  onBackToActive: () => void
  onOpenReview: (analyze?: boolean) => void
  send: Send
}) {
  const iVoted = myName in round.votes
  const revealed =
    round.phase === 'revealed' ||
    round.phase === 'discussion' ||
    round.phase === 'proposed' ||
    round.phase === 'committed'

  return (
    <div className="space-y-4">
      {viewing && viewing !== activeKey && (
        <p className="flex items-center justify-between rounded-lg border border-indigo-900/60 bg-indigo-950/50 px-4 py-2 text-sm text-indigo-300">
          Viewing {viewing} — a different round is active.
          <button
            onClick={onBackToActive}
            className="text-xs font-semibold text-indigo-200 hover:text-white"
          >
            Back to active round →
          </button>
        </p>
      )}
      {round.closed && (
        <p className="rounded-lg border border-slate-700 bg-slate-900/60 px-4 py-2 text-sm text-slate-400">
          This round is closed
          {round.committed && ` — committed ${round.proposed_points} SP`}
          . Pick the next ticket to continue.
        </p>
      )}
      {ticket && roundIsActive && (
        <div className="rounded-xl border border-slate-800 bg-slate-900 p-5">
          <div className="flex items-center justify-between gap-3">
            <h3 className="text-lg font-semibold">
              {ticket.key} — {ticket.summary}
            </h3>
            {round.timer_ends_at && (
              <TimerChip endsAt={round.timer_ends_at} />
            )}
          </div>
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
            Discussing this ticket — field-change requests are captured
            for review; cards open when the Scrum Master starts
            estimating.
          </p>
          {isSM && (
            <div className="flex flex-wrap items-center gap-3">
              <button
                onClick={() => onOpenReview(true)}
                className={`rounded-lg px-4 py-2 text-sm font-semibold ${
                  readyForReview
                    ? 'animate-pulse bg-amber-600 text-white hover:bg-amber-500'
                    : 'bg-amber-700/60 text-amber-100 hover:bg-amber-600'
                }`}
              >
                {readyForReview ? 'Ready for review' : 'Review changes'}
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
            {FIBONACCI_DECK.map((v, i) => (
              <button
                key={v}
                onClick={() => send({ action: 'vote', value: v })}
                title={`Vote ${v} — key ${i + 1}`}
                className={`relative h-20 w-14 rounded-xl border text-xl font-bold transition
                  ${
                    round.votes[myName] === v
                      ? 'border-indigo-400 bg-indigo-600'
                      : 'border-slate-700 bg-slate-800 hover:border-indigo-500 hover:bg-slate-700'
                  }`}
              >
                {v}
                <span
                  aria-hidden="true"
                  className="absolute bottom-1 right-1.5 rounded bg-slate-950/60 px-1 text-[10px] font-normal text-slate-500"
                >
                  {i + 1}
                </span>
              </button>
            ))}
          </div>
        </div>
      )}
      {roundIsActive && round.phase === 'voting' && isSM && (
        <p className="text-sm text-slate-400">
          The team is voting — track progress in the Participants panel.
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
          {round.analyzing &&
            round.phase === 'revealed' &&
            !round.closed && (
              <p className="mt-3 animate-pulse text-sm text-indigo-300">
                Pilot is weighing the votes…
              </p>
            )}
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
          {(round.phase === 'revealed' || round.phase === 'discussion') && (
            <button
              onClick={() => send({ action: 'propose' })}
              title="Ask the Pilot for an estimate — key R"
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
                onClick={() => onOpenReview()}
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
              <span className="text-sm text-slate-400">or adjust to</span>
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
          {/* revote — the spread didn't converge; wipe the deck and
              let the team vote again on the same ticket */}
          {['voting', 'revealed', 'discussion', 'proposed'].includes(
            round.phase
          ) && (
            <button
              onClick={() => send({ action: 'revote' })}
              title="Clear all votes and re-open the deck"
              className="rounded-lg border border-amber-700/60 bg-amber-950/40 px-4 py-2 text-sm font-semibold text-amber-300 hover:bg-amber-900/40"
            >
              Revote
            </button>
          )}
          {/* timebox — optional; the deadline broadcasts once, expiry
              nudges, never forces */}
          <select
            value=""
            onChange={(e) =>
              send({ action: 'timer', value: Number(e.target.value) })
            }
            title="Timebox the round — a nudge lands when it expires"
            className="rounded-lg border border-slate-700 bg-slate-950 px-2 py-1.5 text-xs text-slate-300"
          >
            <option value="">⏱ timer…</option>
            <option value={60}>1 min</option>
            <option value={120}>2 min</option>
            <option value={180}>3 min</option>
            <option value={300}>5 min</option>
            <option value={0}>clear</option>
          </select>
          <button
            onClick={() => send({ action: 'close' })}
            className="rounded-lg bg-slate-700 px-4 py-2 text-sm font-semibold hover:bg-slate-600"
          >
            Close round
          </button>
        </div>
      )}
    </div>
  )
}
