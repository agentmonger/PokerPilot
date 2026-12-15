// Copyright (C) 2026 PokerPilot contributors
// SPDX-License-Identifier: AGPL-3.0-only
import { useState } from 'react'
import type { SessionStats } from '../lib/session'

// end-session confirm — the room closes for EVERYONE and everyone
// lands on the wrap-up screen, so this stops a click-and-go SM and
// spells out what the session did before it's gone. The optional note
// rides along — the facilitator weaves it into the wrap-up line
export default function EndSessionModal({
  participants,
  stats,
  onConfirm,
  onClose,
}: {
  participants: number
  stats: SessionStats | null
  onConfirm: (note: string, postJira: boolean) => void
  onClose: () => void
}) {
  const [note, setNote] = useState('')
  const [postJira, setPostJira] = useState(true)
  const committed = (stats?.committed.length ?? 0) > 0
  return (
    <div
      className="fixed inset-0 z-20 flex items-center justify-center bg-black/60 p-3 sm:p-6"
      onClick={onClose}
      onKeyDown={(e) => e.stopPropagation()}
    >
      <div
        className="w-full max-w-md space-y-4 rounded-xl border border-slate-700 bg-slate-900 p-5"
        onClick={(e) => e.stopPropagation()}
      >
        <h3 className="text-lg font-semibold text-slate-100">
          End this session?
        </h3>
        <p className="text-sm text-slate-400">
          The room closes for all {participants} participant
          {participants === 1 ? '' : 's'} and everyone sees the
          wrap-up. This can't be undone — nobody can rejoin after.
        </p>
        {stats && stats.covered.length > 0 && (
          <p className="rounded-lg bg-slate-800/70 px-3 py-2 text-xs text-slate-300">
            {stats.covered.length} ticket
            {stats.covered.length === 1 ? '' : 's'} covered ·{' '}
            {stats.totalSP} SP committed
            {stats.preSetSP > 0 &&
              ` · ${stats.preSetSP} SP already set`}
          </p>
        )}
        <div>
          <label className="mb-1 block text-xs font-medium text-slate-400">
            A word for the team (optional)
          </label>
          <textarea
            value={note}
            onChange={(e) => setNote(e.target.value)}
            rows={2}
            maxLength={4000}
            placeholder="e.g. Great sprint planning — see you all Monday!"
            className="w-full resize-none rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-200 outline-none focus:border-indigo-500"
          />
          <p className="mt-1 text-xs text-slate-500">
            The facilitator weaves your words into the wrap-up everyone
            sees.
          </p>
        </div>
        {committed && (
          <label className="flex cursor-pointer items-start gap-2 text-sm text-slate-300">
            <input
              type="checkbox"
              checked={postJira}
              onChange={(e) => setPostJira(e.target.checked)}
              className="mt-0.5 accent-indigo-500"
            />
            <span>
              Post a wrap-up comment to each estimated ticket
              <span className="block text-xs text-slate-500">
                SP + votes + discussion notes land on the ticket in Jira —
                the audit trail of how the estimate was reached.
              </span>
            </span>
          </label>
        )}
        <div className="flex justify-end gap-2">
          <button
            onClick={onClose}
            className="rounded-md bg-slate-700 px-4 py-1.5 text-sm font-semibold hover:bg-slate-600"
          >
            Keep going
          </button>
          <button
            onClick={() => onConfirm(note.trim(), postJira && committed)}
            className="rounded-md bg-rose-700 px-4 py-1.5 text-sm font-semibold text-white hover:bg-rose-600"
          >
            End session
          </button>
        </div>
      </div>
    </div>
  )
}
