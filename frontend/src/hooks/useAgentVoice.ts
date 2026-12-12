// Copyright (C) 2026 PokerPilot contributors
// SPDX-License-Identifier: AGPL-3.0-only
import { useEffect, useRef } from 'react'
import { speak, speakableText } from '../voice'

// Speaks each new agent_log entry + private whisper while `tts` is on.
// Cursors mean toggling on never replays the backlog — only new lines.
export function useAgentVoice(
  tts: boolean,
  agentLog?: string[],
  whispers?: string[]
) {
  const logCursor = useRef(0)
  const whisperCursor = useRef(0)

  useEffect(() => {
    if (!tts || !agentLog) {
      logCursor.current = agentLog?.length ?? 0
      return
    }
    const fresh = agentLog.slice(logCursor.current)
    logCursor.current = agentLog.length
    for (const m of fresh) speak(speakableText(m))
  }, [agentLog?.length, tts])

  useEffect(() => {
    if (!tts || !whispers) {
      whisperCursor.current = whispers?.length ?? 0
      return
    }
    const fresh = whispers.slice(whisperCursor.current)
    whisperCursor.current = whispers.length
    for (const w of fresh) speak(w)
  }, [whispers?.length, tts])

  useEffect(() => () => speechSynthesis.cancel(), [])
}
