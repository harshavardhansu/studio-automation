import { useCallback, useState } from 'react'

type History<T> = {
  past: T[]
  now: T
  next: T[]
  /** What the last change touched, and when it was made. */
  touched: string
  at: number
}

const STEPS = 100
/** Whoever types a word or moves something bit by bit takes it back as a whole. */
const PAUSE = 2000
/** One action can make several changes, for example when an activity is deleted with its connections. */
const MOMENT = 50

/** The places in which two values differ, such as "/nodes/2/label". */
function differences(a: unknown, b: unknown, place = ''): string[] {
  if (Object.is(a, b)) return []
  if (!a || !b || typeof a !== 'object' || typeof b !== 'object' || Array.isArray(a) !== Array.isArray(b)) return [place]
  const [x, y] = [a as Record<string, unknown>, b as Record<string, unknown>]
  return [...new Set([...Object.keys(x), ...Object.keys(y)])].flatMap((key) => differences(x[key], y[key], `${place}/${key}`))
}

function changed<T>(h: History<T>, now: T, at: number): History<T> {
  const touched = differences(h.now, now).join()
  if (!touched) return h
  const together = h.past.length > 0 && (at - h.at < MOMENT || (touched === h.touched && at - h.at < PAUSE))
  if (!together) return { past: [...h.past, h.now].slice(-STEPS), now, next: [], touched, at }
  // Somebody typed a letter and deleted it again.
  const undone = differences(h.past.at(-1), now).length === 0
  return { past: undone ? h.past.slice(0, -1) : h.past, now, next: [], touched, at: undone ? 0 : at }
}

/** Whether keys go into a text. There, the browser takes back what was typed. A checkbox or a list has nothing to take back. */
export const inText = (target: EventTarget | null) =>
  target instanceof HTMLElement && target.matches('textarea:not([readonly]), input:not([readonly], [type="checkbox"], [type="radio"])')

/** A value whose changes can be taken back. {before}: what was there before the first value took its place. */
export function useHistory<T>(first: T, before?: T) {
  const [history, setHistory] = useState<History<T>>({ past: before === undefined ? [] : [before], now: first, next: [], touched: '', at: 0 })
  const change = useCallback((make: (now: T) => T) => {
    const at = Date.now()
    setHistory((h) => changed(h, make(h.now), at))
  }, [])
  const undo = useCallback(
    () => setHistory((h) => (h.past.length ? { past: h.past.slice(0, -1), now: h.past.at(-1)!, next: [h.now, ...h.next], touched: '', at: 0 } : h)),
    [],
  )
  const redo = useCallback(
    () => setHistory((h) => (h.next.length ? { past: [...h.past, h.now], now: h.next[0], next: h.next.slice(1), touched: '', at: 0 } : h)),
    [],
  )
  return { now: history.now, change, undo, redo, canUndo: history.past.length > 0, canRedo: history.next.length > 0 }
}
