import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { inText, useHistory } from './history'

type Drawing = { nodes: { id: string; label?: string }[]; layout?: Record<string, { x: number }> }
const empty: Drawing = { nodes: [] }

beforeEach(() => void vi.useFakeTimers())
afterEach(() => void vi.useRealTimers())

function setup(first: Drawing = empty, before?: Drawing) {
  const { result } = renderHook(() => useHistory(first, before))
  return {
    now: () => result.current.now,
    can: () => [result.current.canUndo, result.current.canRedo],
    undo: () => act(() => result.current.undo()),
    redo: () => act(() => result.current.redo()),
    /** Some time after the change before. */
    change: (make: (d: Drawing) => Drawing, after = 5000) => act(() => {
      vi.advanceTimersByTime(after)
      result.current.change(make)
    }),
  }
}
const add = (id: string) => (d: Drawing) => ({ ...d, nodes: [...d.nodes, { id }] })
const name = (label: string) => (d: Drawing) => ({ ...d, nodes: d.nodes.map((n, i) => (i === 0 ? { ...n, label } : n)) })

it('takes changes back one by one and makes them again', () => {
  const h = setup()
  expect(h.can()).toEqual([false, false])
  h.undo()
  h.change(add('a'))
  h.change(add('b'))
  h.undo()
  expect(h.now()).toEqual({ nodes: [{ id: 'a' }] })
  expect(h.can()).toEqual([true, true])
  h.undo()
  expect(h.now()).toEqual(empty)
  h.redo()
  h.redo()
  expect(h.now()).toEqual({ nodes: [{ id: 'a' }, { id: 'b' }] })
  expect(h.can()).toEqual([true, false])
  // After a new change, there is nothing to make again.
  h.undo()
  h.change(add('c'))
  expect(h.can()).toEqual([true, false])
  expect(h.now()).toEqual({ nodes: [{ id: 'a' }, { id: 'c' }] })
})

it('takes back a typed word as a whole, but not what was done before it', () => {
  const h = setup()
  h.change(add('a'))
  h.change(name('P'), 300)
  h.change(name('Pa'), 300)
  h.change(name('Pay'), 300)
  h.undo()
  expect(h.now()).toEqual({ nodes: [{ id: 'a' }] })
  h.redo()
  expect(h.now().nodes[0].label).toBe('Pay')
  // What is typed after a pause is a step of its own, and so is another place.
  h.change(name('Pay now'), 5000)
  h.change(add('b'), 300)
  h.undo()
  h.undo()
  expect(h.now().nodes).toEqual([{ id: 'a', label: 'Pay' }])
})

it('takes back together what one action did, such as deleting an activity with its connections', () => {
  const h = setup({ nodes: [{ id: 'a' }], layout: { a: { x: 1 } } })
  h.change((d) => ({ ...d, layout: {} }))
  h.change((d) => ({ ...d, nodes: [] }), 3)
  h.undo()
  expect(h.now()).toEqual({ nodes: [{ id: 'a' }], layout: { a: { x: 1 } } })
  expect(h.can()).toEqual([false, true])
})

it('has no step for something that changes nothing', () => {
  const h = setup({ nodes: [{ id: 'a' }] })
  h.change((d) => ({ nodes: d.nodes.map((n) => ({ ...n })) }))
  h.change(name('x'))
  h.change((d) => ({ nodes: d.nodes.map(({ id }) => ({ id })) }), 300)
  expect(h.can()).toEqual([false, false])
})

it('leads back to the saved draft after something else was loaded into it', () => {
  const h = setup({ nodes: [{ id: 'loaded' }] }, empty)
  h.undo()
  expect(h.now()).toEqual(empty)
})

it.each([
  ['<input>', true], ['<textarea></textarea>', true], ['<input readonly>', false], ['<input type="checkbox">', false], ['<button></button>', false],
])('leaves the keys to %s: %s', (html, own) => {
  document.body.innerHTML = html
  expect(inText(document.body.firstElementChild)).toBe(own)
  document.body.innerHTML = ''
})
