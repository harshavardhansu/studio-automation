import { act, renderHook } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { useTooNarrow } from './useTooNarrow'

const usual = window.matchMedia
afterEach(() => Object.defineProperty(window, 'matchMedia', { writable: true, configurable: true, value: usual }))

/** A window whose width changes. */
function screen(narrow: boolean) {
  const listeners = new Set<(e: { matches: boolean }) => void>()
  const query = { matches: narrow, addEventListener: (_: string, f: (e: { matches: boolean }) => void) => listeners.add(f), removeEventListener: (_: string, f: (e: { matches: boolean }) => void) => listeners.delete(f) }
  Object.defineProperty(window, 'matchMedia', { writable: true, configurable: true, value: vi.fn(() => query) })
  return (matches: boolean) => act(() => {
    query.matches = matches
    listeners.forEach((f) => f({ matches }))
  })
}

it('keeps the Studio open when the window gets narrow, so that no work is lost', () => {
  const resize = screen(false)
  const { result } = renderHook(() => useTooNarrow())
  expect(result.current).toBe(false)
  resize(true)
  expect(result.current).toBe(false)
})

it('explains itself on a phone, and opens when there is room', () => {
  const resize = screen(true)
  const { result } = renderHook(() => useTooNarrow())
  expect(result.current).toBe(true)
  resize(false)
  expect(result.current).toBe(false)
  resize(true)
  expect(result.current).toBe(false)
})
