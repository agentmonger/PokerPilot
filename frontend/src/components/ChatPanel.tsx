// Copyright (C) 2026 PokerPilot contributors
// SPDX-License-Identifier: AGPL-3.0-only
import { useEffect, useRef } from 'react'
import { AGENT, type Send } from '../lib/session'
import VoiceBar from './VoiceBar'

export default function ChatPanel({
  title,
  agentLog,
  whispers,
  myName,
  tts,
  onToggleTts,
  chat,
  setChat,
  pm,
  setPm,
  roundIsActive,
  send,
  onError,
}: {
  title: string
  agentLog: string[]
  whispers: string[]
  myName: string
  tts: boolean
  onToggleTts: () => void
  chat: string
  setChat: (v: string) => void
  pm: boolean
  setPm: (v: boolean) => void
  roundIsActive: boolean
  send: Send
  onError: (m: string) => void
}) {
  const logRef = useRef<HTMLDivElement>(null)

  // auto-scroll agent log
  useEffect(() => {
    logRef.current?.scrollTo(0, logRef.current.scrollHeight)
  }, [agentLog.length])

  const submitChat = () => {
    if (chat.trim()) {
      send({ action: 'chat', text: chat.trim(), pm })
      setChat('')
    }
  }

  // lg gets the sticky full-height rail; mobile caps the log so a
  // long session can't bury the composer below the fold
  return (
    <div className="flex max-h-[60vh] flex-col self-start rounded-xl border border-slate-800 bg-slate-900 lg:sticky lg:top-6 lg:h-[calc(100vh-6rem)] lg:max-h-none">
      <div className="flex items-center justify-between border-b border-slate-800 p-3">
        <p className="text-sm font-semibold text-slate-300">{title}</p>
        <button
          onClick={onToggleTts}
          className={`rounded px-2 py-0.5 text-xs ${
            tts
              ? 'bg-indigo-600 text-white'
              : 'bg-slate-800 text-slate-400 hover:text-slate-200'
          }`}
        >
          voice {tts ? 'on' : 'off'}
        </button>
      </div>

      <div ref={logRef} className="flex-1 space-y-3 overflow-y-auto p-3">
        {agentLog.map((m, i) => {
          // "**name asked:** text\n\nagent reply" -> speaker + agent bubbles
          const q = m.match(
            /^\*\*(.+?) asked:\*\* ([\s\S]*?)\n\n([\s\S]*)$/
          )
          const qOnly = m.match(/^\*\*(.+?) asked:\*\* ([\s\S]*)$/)
          if (!q && qOnly) {
            return (
              <div
                key={i}
                className="rounded-lg border border-indigo-900/60 bg-indigo-950/50 p-2 text-sm"
              >
                <span className="mr-1.5 font-semibold text-indigo-300">
                  {qOnly[1] === myName ? 'You' : qOnly[1]}:
                </span>
                <span className="text-slate-200">{qOnly[2]}</span>
                <span className="mt-1 block text-xs text-slate-500">
                  answered privately
                </span>
              </div>
            )
          }
          if (q) {
            return (
              <div key={i} className="space-y-1.5">
                <div className="rounded-lg border border-indigo-900/60 bg-indigo-950/50 p-2 text-sm">
                  <span className="mr-1.5 font-semibold text-indigo-300">
                    {q[1] === myName ? 'You' : q[1]}:
                  </span>
                  <span className="text-slate-200">{q[2]}</span>
                </div>
                <div className="whitespace-pre-wrap rounded-lg bg-slate-800/70 p-2 text-sm text-slate-200">
                  <span className="mb-1 block text-xs font-semibold text-indigo-400">
                    {AGENT.emoji} {AGENT.name}
                  </span>
                  {q[3]}
                </div>
              </div>
            )
          }
          return (
            <div
              key={i}
              className="whitespace-pre-wrap rounded-lg bg-slate-800/70 p-2 text-sm text-slate-200"
            >
              <span className="mb-1 block text-xs font-semibold text-indigo-400">
                {AGENT.emoji} {AGENT.name}
              </span>
              {m}
            </div>
          )
        })}
        {whispers.map((w, i) => {
          // "**You asked:** q\n\nreply" -> styled question + answer
          const pw = w.match(
            /^\*\*You asked:\*\* ([\s\S]*?)\n\n([\s\S]*)$/
          )
          return (
            <div
              key={`w${i}`}
              className="space-y-1.5 whitespace-pre-wrap rounded-lg border border-dashed border-violet-700/60 bg-violet-950/40 p-2 text-sm text-violet-200"
            >
              <span className="block text-xs text-violet-400">
                private — only you see this
              </span>
              {pw ? (
                <>
                  <span className="block text-violet-300/90">
                    You: {pw[1]}
                  </span>
                  <span className="block">{pw[2]}</span>
                </>
              ) : (
                w
              )}
            </div>
          )
        })}
      </div>

      {/* chat — goes to the active round's facilitator, or the session
          log when no round is open */}
      <div className="flex flex-wrap gap-2 border-t border-slate-800 p-3">
        <input
          value={chat}
          onChange={(e) => setChat(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter') submitChat()
          }}
          placeholder={
            roundIsActive
              ? `Chat as ${myName || '…'} — number = vote while voting`
              : `Chat as ${myName || '…'}`
          }
          className="flex-1 rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm outline-none focus:border-indigo-500"
        />
        <label
          title="Private — only you see the reply (or type /pm …)"
          className={`flex items-center gap-1.5 rounded-lg border px-2.5 text-xs ${
            pm
              ? 'border-violet-600 bg-violet-950/60 text-violet-300'
              : 'border-slate-700 text-slate-400 hover:text-slate-200'
          }`}
        >
          <input
            type="checkbox"
            checked={pm}
            onChange={(e) => setPm(e.target.checked)}
            className="accent-violet-500"
          />
          private
        </label>
        <VoiceBar
          onText={(t) => send({ action: 'chat', text: t, pm })}
          onError={onError}
        />
        <button
          onClick={submitChat}
          className="rounded-lg bg-indigo-600 px-3 py-2 text-sm font-semibold hover:bg-indigo-500"
        >
          Ask
        </button>
      </div>
    </div>
  )
}
