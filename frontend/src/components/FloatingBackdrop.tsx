// Copyright (C) 2026 PokerPilot contributors
// SPDX-License-Identifier: AGPL-3.0-only
import type { CSSProperties } from 'react'
import { floatSpots } from '../lib/session'

// the quiet brand backdrop for entry screens — card values drift in,
// swell, and reappear elsewhere, like the wrap-up's floating names
// but generic. Deliberately faint and slow: it's first-impression
// polish, not a screensaver. Confetti + real names stay exclusive to
// the celebration screen so ending a session still feels earned.
const DECK = ['1', '2', '3', '5', '8', '13', '21', '?', '☕']

const DRIFT_CSS = `
@keyframes pp-drift {
  0%, 100% { opacity: 0; transform: scale(0.5) rotate(var(--tilt)); }
  15%, 70% { opacity: 0.16; transform: scale(1.1) rotate(var(--tilt)); }
  85% { opacity: 0; transform: scale(1.3) rotate(var(--tilt)); }
}
`

export default function FloatingBackdrop({
  items = DECK,
}: {
  items?: string[]
}) {
  return (
    <div
      className="pointer-events-none fixed inset-0 overflow-hidden"
      aria-hidden
    >
      <style>{DRIFT_CSS}</style>
      {floatSpots(items, 3, true).map((s) => (
        <span
          key={s.key}
          className="absolute select-none text-2xl font-bold text-indigo-300"
          style={
            {
              left: `${s.left}%`,
              top: `${s.top}%`,
              animation: `pp-drift ${14 + (s.seed % 6)}s ease-in-out ${
                s.rep * 5 + (s.seed % 7)
              }s infinite`,
              '--tilt': `${(s.seed % 40) - 20}deg`,
            } as CSSProperties
          }
        >
          {s.text}
        </span>
      ))}
    </div>
  )
}
