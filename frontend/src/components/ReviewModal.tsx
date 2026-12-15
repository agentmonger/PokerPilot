// Copyright (C) 2026 PokerPilot contributors
// SPDX-License-Identifier: AGPL-3.0-only
import type { RoundState, TicketChange } from '../types'
import type { Send } from '../lib/session'

// commit review — everything about to land in Jira, editable: the SM
// signs off on the real text, not on what the agent meant to write
export default function ReviewModal({
  round,
  changes,
  analyzing,
  applyResult,
  commentDraft,
  setCommentDraft,
  changeDrafts,
  setChangeDrafts,
  droppedIds,
  setDroppedIds,
  send,
  onClose,
}: {
  round: RoundState | null
  changes: TicketChange[]
  analyzing: boolean
  applyResult: string | null
  commentDraft: string
  setCommentDraft: (v: string) => void
  changeDrafts: Record<string, string>
  setChangeDrafts: (v: Record<string, string>) => void
  droppedIds: string[]
  setDroppedIds: (v: string[]) => void
  send: Send
  onClose: () => void
}) {
  const kept = changes.filter((c) => !droppedIds.includes(c.id))

  const submitChanges = () => {
    const values: Record<string, string> = {}
    for (const c of changes) {
      if (droppedIds.includes(c.id)) continue
      const v = (changeDrafts[c.id] ?? c.value).trim()
      if (v) values[c.id] = v
    }
    send({ action: 'submit_changes', values, dropped: droppedIds })
  }

  return (
    <div
      className="fixed inset-0 z-20 flex items-center justify-center bg-black/60 p-3 sm:p-6"
      onClick={onClose}
      onKeyDown={(e) => e.stopPropagation()}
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
            onClick={onClose}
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
          kept.length === 0 &&
          !applyResult && (
            <p className="text-xs text-slate-500">
              No field changes detected in the discussion.
            </p>
          )
        )}
        {kept.length > 0 && (
          <div className="space-y-2">
            <p className="text-xs font-medium text-amber-300">
              Field changes — edit freely, ✕ drops a row
            </p>
            {kept.map((c) => (
              <div key={c.id} className="rounded-lg bg-slate-800/70 p-2">
                <div className="flex items-center justify-between gap-2">
                  <span className="font-mono text-xs text-indigo-400">
                    {c.ticket_key} · {c.field}
                  </span>
                  <button
                    onClick={() => setDroppedIds([...droppedIds, c.id])}
                    title="Drop this change"
                    className="text-slate-500 hover:text-red-400"
                  >
                    ✕
                  </button>
                </div>
                {c.reason && (
                  <p className="mt-1 text-xs text-slate-500">{c.reason}</p>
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
              onClick={submitChanges}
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
            Close this and use Approve {round.proposed_points} SP below —
            your edited comment posts with it.
          </p>
        )}
      </div>
    </div>
  )
}
