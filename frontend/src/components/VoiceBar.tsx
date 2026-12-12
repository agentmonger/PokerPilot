// Copyright (C) 2026 PokerPilot contributors
// SPDX-License-Identifier: AGPL-3.0-only
import { useRef, useState } from 'react'

// Voice input bar: mode picker + Talk button. Speech becomes chat text
// via onText; failures surface via onError. Self-contained — deleting
// this file removes all voice input.

type VoiceMode = 'off' | 'browser' | 'whisper'

interface SpeechRecognitionLike {
  lang: string
  onresult: (e: {
    results: ArrayLike<{ 0: { transcript: string }; isFinal: boolean }>
  }) => void
  onend: () => void
  onerror: () => void
  start: () => void
  stop: () => void
}

export default function VoiceBar({
  onText,
  onError,
}: {
  onText: (text: string) => void
  onError: (message: string) => void
}) {
  const [mode, setMode] = useState<VoiceMode>('off')
  const [listening, setListening] = useState(false)
  const recRef = useRef<MediaRecorder | null>(null)
  const speechRef = useRef<SpeechRecognitionLike | null>(null)

  const send = (text: string) => text.trim() && onText(text.trim())

  const start = async () => {
    if (mode === 'browser') {
      const w = window as unknown as Record<string, unknown>
      const SR = w.SpeechRecognition ?? w.webkitSpeechRecognition
      if (!SR) {
        onError(
          'Browser speech recognition not supported here — try whisper mode'
        )
        return
      }
      const rec = new (SR as new () => SpeechRecognitionLike)()
      rec.lang = 'en-US'
      rec.onresult = (e) => {
        const last = e.results[e.results.length - 1]
        if (last.isFinal) send(last[0].transcript)
      }
      rec.onend = () => setListening(false)
      rec.onerror = () => setListening(false)
      speechRef.current = rec
      rec.start()
      setListening(true)
      return
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: true,
      })
      const rec = new MediaRecorder(stream)
      const chunks: Blob[] = []
      rec.ondataavailable = (e) => chunks.push(e.data)
      rec.onstop = async () => {
        stream.getTracks().forEach((t) => t.stop())
        const ext = rec.mimeType.includes('ogg') ? '.ogg' : '.webm'
        const fd = new FormData()
        fd.append(
          'audio',
          new Blob(chunks, { type: rec.mimeType }),
          `voice${ext}`
        )
        try {
          const r = await fetch('/api/transcribe', {
            method: 'POST',
            body: fd,
          })
          const d = await r.json()
          if (d.text?.trim()) send(d.text)
          else onError(d.detail ?? 'No speech detected')
        } catch {
          onError('Transcription failed — is the backend up?')
        }
      }
      recRef.current = rec
      rec.start()
      setListening(true)
    } catch {
      onError('Microphone access denied')
    }
  }

  const stop = () => {
    speechRef.current?.stop()
    recRef.current?.stop()
    setListening(false)
  }

  return (
    <>
      <select
        value={mode}
        onChange={(e) => {
          stop()
          setMode(e.target.value as VoiceMode)
        }}
        title="Voice input mode"
        className="rounded-lg border border-slate-700 bg-slate-950 px-1 text-xs text-slate-300"
      >
        <option value="off">mic: off</option>
        <option value="browser">mic: browser</option>
        <option value="whisper">mic: whisper</option>
      </select>
      {mode !== 'off' && (
        <button
          onClick={listening ? stop : start}
          className={`rounded-lg px-3 py-2 text-sm font-semibold ${
            listening
              ? 'bg-rose-600 hover:bg-rose-500'
              : 'bg-slate-700 hover:bg-slate-600'
          }`}
        >
          {listening ? 'Stop' : 'Talk'}
        </button>
      )}
    </>
  )
}
