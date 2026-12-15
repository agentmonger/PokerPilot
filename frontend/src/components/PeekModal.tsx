// Copyright (C) 2026 PokerPilot contributors
// SPDX-License-Identifier: AGPL-3.0-only
import type { Ticket } from '../types'

// ticket peek — read-only details for ANY listed ticket; voters can
// pre-read upcoming work while a round runs elsewhere
export default function PeekModal({
  ticket,
  isActive,
  onClose,
}: {
  ticket: Ticket
  isActive: boolean
  onClose: () => void
}) {
  return (
    <div
      className="fixed inset-0 z-20 flex items-center justify-center bg-black/60 p-3 sm:p-6"
      onClick={onClose}
      onKeyDown={(e) => e.stopPropagation()}
    >
      <div
        className="max-h-[80vh] w-full max-w-lg space-y-3 overflow-y-auto rounded-xl border border-slate-700 bg-slate-900 p-5"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-3">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-mono text-sm text-indigo-400">
              {ticket.key}
            </span>
            <span className="rounded bg-slate-800 px-2 py-0.5 text-xs text-slate-300">
              {ticket.type}
            </span>
            <span className="rounded bg-slate-800 px-2 py-0.5 text-xs text-slate-400">
              {ticket.status}
            </span>
            {ticket.story_points != null && (
              <span className="rounded bg-emerald-900 px-2 py-0.5 text-xs text-emerald-300">
                {ticket.story_points} SP
              </span>
            )}
            {ticket.labels.map((l) => (
              <span
                key={l}
                className="rounded bg-slate-800 px-2 py-0.5 text-xs text-slate-400"
              >
                {l}
              </span>
            ))}
          </div>
          <div className="flex shrink-0 items-center gap-2">
            {ticket.url && (
              <a
                href={ticket.url}
                target="_blank"
                rel="noreferrer"
                className="rounded-lg border border-indigo-800 bg-indigo-950/50 px-2.5 py-1 text-xs font-medium text-indigo-300 hover:border-indigo-600 hover:text-indigo-200"
              >
                Open in Jira ↗
              </a>
            )}
            <button
              onClick={onClose}
              className="text-slate-400 hover:text-slate-200"
            >
              ✕
            </button>
          </div>
        </div>
        {isActive && (
          <p className="rounded-lg bg-amber-950/50 px-3 py-1.5 text-xs text-amber-300">
            This is the ticket being estimated right now.
          </p>
        )}
        <h3 className="font-semibold text-slate-100">{ticket.summary}</h3>
        {ticket.description ? (
          <p className="whitespace-pre-wrap text-sm text-slate-300">
            {ticket.description}
          </p>
        ) : (
          <p className="text-sm italic text-slate-500">No description.</p>
        )}
        <p className="text-xs text-slate-500">
          {ticket.assignee
            ? `Assignee: ${ticket.assignee}`
            : 'Unassigned'}
          {ticket.reporter ? ` · Reporter: ${ticket.reporter}` : ''}
          {ticket.sprint ? ` · Sprint: ${ticket.sprint}` : ''}
        </p>
        {/* every other field Jira exposes — Acceptance Criteria,
            Priority, per-project customs — labeled by Jira itself.
            ?? guards: a state from an older backend lacks the field
            entirely, and undefined must not crash the render */}
        {Object.entries(ticket.extra ?? {}).length > 0 && (
          <div className="space-y-1.5 border-t border-slate-800 pt-3">
            {Object.entries(ticket.extra ?? {}).map(([name, val]) => (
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
        {(ticket.links ?? []).length > 0 && (
          <div>
            <p className="mb-1 text-xs font-medium text-slate-400">
              Linked issues ({(ticket.links ?? []).length})
            </p>
            <ul className="space-y-1.5">
              {(ticket.links ?? []).map((l) => (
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
        {ticket.comments.length > 0 && (
          <div>
            <p className="mb-1 text-xs font-medium text-slate-400">
              Comments ({ticket.comments.length})
            </p>
            <ul className="space-y-1.5">
              {ticket.comments.map((c, i) => (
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
  )
}
