// Copyright (C) 2026 PokerPilot contributors
// SPDX-License-Identifier: AGPL-3.0-only
// Voice output (TTS) helpers — all browser speechSynthesis usage lives
// here. Delete with useAgentVoice.ts + VoiceBar.tsx to remove voice.

// strip "**name asked:** question\n\nreply" wrappers for speech
export function speakableText(m: string): string {
  const q = m.match(/^\*\*(.+?) asked:\*\* [\s\S]*?\n\n([\s\S]*)$/)
  if (q) return q[2]
  const qOnly = m.match(/^\*\*(.+?) asked:\*\* ([\s\S]*)$/)
  return qOnly ? `${qOnly[1]} asked: ${qOnly[2]}` : m
}

export function speak(text: string): void {
  speechSynthesis.speak(new SpeechSynthesisUtterance(text))
}

export function cancelSpeech(): void {
  speechSynthesis.cancel()
}
