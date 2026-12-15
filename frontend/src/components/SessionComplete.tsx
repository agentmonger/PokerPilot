// Copyright (C) 2026 PokerPilot contributors
// SPDX-License-Identifier: AGPL-3.0-only
import { useState } from 'react'
import {
  currentSeason,
  floatSpots,
  type Season,
  type SessionStats,
} from '../lib/session'

// confetti pieces — generated once per render, pure CSS animation so
// no JS timer keeps running after the screen is dismissed
const PIECES = 36

// seasonal dressing for the wrap-up — a glyph rides the flake-sway
// animation when the season has one; summer keeps spinning bars in
// sun-warm colors
const SEASON_FX: Record<Season, { glyph?: string; colors: string[] }> = {
  winter: { glyph: '❄', colors: ['#e0f2fe', '#bae6fd', '#f0f9ff'] },
  spring: { glyph: '❀', colors: ['#f9a8d4', '#fbcfe8', '#f472b6'] },
  summer: { colors: ['#fbbf24', '#f97316', '#fde047', '#34d399'] },
  autumn: { glyph: '🍂', colors: ['#fb923c', '#fbbf24', '#b45309'] },
}

const CONFETTI_CSS = `
@keyframes pp-confetti {
  0% { transform: translateY(-10vh) rotate(0deg); opacity: 1; }
  100% { transform: translateY(105vh) rotate(720deg); opacity: 0.4; }
}
@keyframes pp-flake {
  0% { transform: translate(0, -10vh); opacity: 0; }
  10% { opacity: 0.9; }
  50% { transform: translate(3vw, 45vh); }
  100% { transform: translate(-2vw, 105vh); opacity: 0.5; }
}
@keyframes pp-namefloat {
  0%, 100% { opacity: 0; transform: scale(0.4); }
  12% { opacity: 0.6; transform: scale(1); }
  45% { opacity: 0.6; transform: scale(1.3); }
  62% { opacity: 0; transform: scale(1.5); }
}
`

// session wrap-up — the Scrum Master ended the room for everyone:
// celebrate what got done and credit everyone who took part. The
// frame stays constant; the headline and superlatives are generated
// from THIS session so no two wrap-ups read the same.
export default function SessionComplete({
  headline,
  message,
  names,
  stats,
  recap,
  superlatives,
  onLeave,
  season = currentSeason(),
}: {
  headline: string
  message: string | null
  names: string[]
  stats: SessionStats | null
  // the same recap as markdown — copied for sprint notes / Slack
  recap: string | null
  superlatives: { title: string; name: string }[]
  onLeave: () => void
  season?: Season
}) {
  const fx = SEASON_FX[season]
  const [copied, setCopied] = useState(false)

  const copyRecap = async () => {
    if (!recap) return
    try {
      await navigator.clipboard.writeText(recap)
    } catch {
      const el = document.createElement('textarea')
      el.value = recap
      document.body.appendChild(el)
      el.select()
      document.execCommand('copy')
      el.remove()
    }
    setCopied(true)
    setTimeout(() => setCopied(false), 2000)
  }
  return (
    <div className="fixed inset-0 z-30 overflow-hidden bg-slate-950">
      <style>{CONFETTI_CSS}</style>
      {Array.from({ length: PIECES }, (_, i) =>
        fx.glyph ? (
          // seasonal glyph (snowflake, petal, leaf) sways down — no spin
          <span
            key={i}
            className="absolute select-none"
            style={{
              left: `${(i * 137) % 100}%`,
              top: `-${(i % 6) * 4}vh`,
              fontSize: `${11 + (i % 3) * 5}px`,
              animation: `pp-flake ${5 + (i % 5)}s linear ${
                (i % 8) * 0.6
              }s infinite`,
            }}
          >
            {fx.glyph}
          </span>
        ) : (
          // confetti bars — summer's sun-warm palette, spinning
          <span
            key={i}
            className="absolute block h-3 w-2 rounded-sm"
            style={{
              left: `${(i * 137) % 100}%`,
              top: `-${(i % 6) * 4}vh`,
              backgroundColor: fx.colors[i % fx.colors.length],
              animation: `pp-confetti ${3 + (i % 4)}s linear ${
                (i % 8) * 0.4
              }s infinite`,
              transform: `rotate(${(i * 47) % 360}deg)`,
            }}
          />
        )
      )}

      {/* the team zooms through the backdrop — every name swells in,
          vanishes, then pops up somewhere NEW on the next visit. Three
          copies per name with staggered delays simulate the hops */}
      {floatSpots(names).map((s) => (
        <span
          key={s.key}
          className="pointer-events-none absolute select-none whitespace-nowrap text-lg font-semibold text-indigo-300/40"
          style={{
            left: `${s.left}%`,
            top: `${s.top}%`,
            animation: `pp-namefloat 12s ease-in-out ${
              s.rep * 4 + (s.seed % 5) * 0.7
            }s infinite`,
          }}
        >
          {s.text}
        </span>
      ))}

      <div className="relative flex h-full items-center justify-center p-6">
        <div className="w-full max-w-md rounded-2xl border border-slate-700/50 bg-slate-900/60 p-8 text-center shadow-2xl shadow-indigo-950/50 backdrop-blur-sm">
          <p className="mb-2 text-5xl">🎉</p>
          <h2 className="text-2xl font-bold text-slate-100">{headline}</h2>
          <p className="mt-2 text-sm text-slate-400">
            {message ??
              'Great estimating, team — the Scrum Master has wrapped this session.'}
          </p>

          {superlatives.length > 0 && (
            <div className="mt-4 flex flex-wrap justify-center gap-2">
              {superlatives.map((s) => (
                <span
                  key={s.title}
                  className="rounded-full border border-amber-800/60 bg-amber-950/40 px-3 py-1 text-xs text-amber-200"
                >
                  {s.title}: <strong>{s.name}</strong>
                </span>
              ))}
            </div>
          )}

          {stats && (stats.covered.length > 0 || stats.preSet.length > 0) && (
            <p className="mt-4 rounded-lg bg-slate-800/70 px-4 py-2 text-sm text-indigo-300">
              {stats.covered.length} ticket
              {stats.covered.length === 1 ? '' : 's'} covered
              {stats.totalSP > 0 && ` · ${stats.totalSP} SP committed`}
              {stats.preSetSP > 0 && ` · ${stats.preSetSP} SP already set`}
            </p>
          )}

          {names.length > 0 && (
            <div className="mt-4">
              <p className="mb-2 text-xs font-medium uppercase tracking-wide text-slate-500">
                With thanks to
              </p>
              <div className="flex flex-wrap justify-center gap-2">
                {names.map((n) => (
                  <span
                    key={n}
                    className="rounded-full bg-indigo-950/80 px-3 py-1 text-sm text-indigo-200"
                  >
                    {n}
                  </span>
                ))}
              </div>
            </div>
          )}

          <div className="mt-6 space-y-3">
            {recap && (
              <button
                onClick={copyRecap}
                className="w-full rounded-lg border border-indigo-700/60 bg-indigo-950/40 py-2.5 text-sm font-semibold text-indigo-300 hover:bg-indigo-900/40"
              >
                {copied ? 'Copied!' : 'Copy recap as markdown'}
              </button>
            )}

            <button
              onClick={onLeave}
              className="w-full rounded-lg bg-indigo-600 py-3 font-semibold hover:bg-indigo-500"
            >
              Back to home
            </button>
          </div>
        </div>
      </div>
    </div>
  )
}
