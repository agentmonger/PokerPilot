// Copyright (C) 2026 PokerPilot contributors
// SPDX-License-Identifier: AGPL-3.0-only
import type { RoundState, SessionState } from '../types'
import type { Send } from '../lib/session'

export default function ParticipantsPanel({
  state,
  isSM,
  myName,
  round,
  roundIsActive,
  send,
}: {
  state: SessionState | null
  isSM: boolean
  myName: string
  round: RoundState | null
  roundIsActive: boolean
  send: Send
}) {
  return (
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
                  onClick={() => send({ action: 'kick', name: p.name })}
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
  )
}
