// Copyright (C) 2026 PokerPilot contributors
// SPDX-License-Identifier: AGPL-3.0-only
import type { RoundState, Ticket } from '../types'

// session summary — what we've covered so far, plus tickets that came
// in already estimated (no round needed)
export default function SessionSummary({
  covered,
  preSet,
}: {
  covered: RoundState[]
  preSet: Ticket[]
}) {
  if (covered.length === 0 && preSet.length === 0) return null
  return (
    <div className="rounded-xl border border-slate-800 bg-slate-900 p-4">
      {/* the stats strip up top carries the counts — this list is the
          per-ticket detail, no need to repeat numbers */}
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
  )
}
