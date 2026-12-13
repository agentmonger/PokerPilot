// @vitest-environment jsdom
// Edge suite — voice.ts speakable wrappers + useAgentVoice cursors.
// The cursor contract matters: toggling TTS on must never replay the
// backlog, and every new line must be spoken exactly once.
import { renderHook } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { useAgentVoice } from '../src/hooks/useAgentVoice'
import { speakableText } from '../src/voice'

const speak = vi.fn()
vi.stubGlobal('speechSynthesis', {
  speak,
  cancel: vi.fn(),
})
vi.stubGlobal(
  'SpeechSynthesisUtterance',
  class {
    constructor(public text: string) {}
  }
)

beforeEach(() => speak.mockClear())

describe('speakableText', () => {
  it('question+reply wrapper → speaks only the reply', () => {
    expect(
      speakableText('**dev asked:** what is this?\n\nIt is a refactor.')
    ).toBe('It is a refactor.')
  })

  it('question-only wrapper → "name asked: question"', () => {
    expect(speakableText('**sam asked:** are we done?')).toBe(
      'sam asked: are we done?'
    )
  })

  it('plain text passes through untouched', () => {
    expect(speakableText('Round open — pick your cards.')).toBe(
      'Round open — pick your cards.'
    )
  })

  it('multiline replies survive the wrapper match', () => {
    expect(
      speakableText('**d asked:** q\n\nline one\nline two')
    ).toBe('line one\nline two')
  })

  it('a name with "**" inside does not false-match', () => {
    // crafted adversarial string — the regex needs the full
    // "**x asked:**" prefix to fire
    const m = 'notes **not-a-name asked:** hmm'
    expect(speakableText(m)).toBe(m)
  })
})

describe('useAgentVoice', () => {
  it('off → speaks nothing; log cursor still tracks length', () => {
    const { rerender } = renderHook(
      ({ tts, log }: { tts: boolean; log: string[] }) =>
        useAgentVoice(tts, log, []),
      { initialProps: { tts: false, log: ['a', 'b'] } }
    )
    expect(speak).not.toHaveBeenCalled()
    // toggling ON later must not replay a/b — only fresh lines
    rerender({ tts: true, log: ['a', 'b'] })
    expect(speak).not.toHaveBeenCalled()
    rerender({ tts: true, log: ['a', 'b', 'c'] })
    expect(speak).toHaveBeenCalledTimes(1)
  })

  it('on → each new log line spoken once, in order', () => {
    const { rerender } = renderHook(
      ({ tts, log }: { tts: boolean; log: string[] }) =>
        useAgentVoice(tts, log, []),
      { initialProps: { tts: true, log: ['first'] } }
    )
    expect(speak).toHaveBeenCalledTimes(1)
    expect(speak.mock.calls[0][0].text).toBe('first')
    rerender({ tts: true, log: ['first', 'second', 'third'] })
    expect(speak).toHaveBeenCalledTimes(3)
    expect(speak.mock.calls[2][0].text).toBe('third')
    // re-render with same length → no double-speak
    rerender({ tts: true, log: ['first', 'second', 'third'] })
    expect(speak).toHaveBeenCalledTimes(3)
  })

  it('whispers have their own cursor', () => {
    const { rerender } = renderHook(
      ({ tts, w }: { tts: boolean; w: string[] }) =>
        useAgentVoice(tts, [], w),
      { initialProps: { tts: true, w: ['private one'] } }
    )
    expect(speak).toHaveBeenCalledTimes(1)
    rerender({ tts: true, w: ['private one', 'private two'] })
    expect(speak).toHaveBeenCalledTimes(2)
  })
})
