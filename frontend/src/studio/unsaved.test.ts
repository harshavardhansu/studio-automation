import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { WorkflowDefinition } from './types'
import { forget, forgetAll, keep, toGoOnWith } from './unsaved'

const drawing = (label: string) => ({ schemaVersion: '1.0', nodes: [{ id: 'start', type: 'start', label }], connections: [] }) as unknown as WorkflowDefinition
const saved = { definition: drawing('saved'), version: 3 }
const work = (label = 'new', draftVersion: number | null = 3, entry = 'e1') => ({ definition: drawing(label), draftVersion, entry })
const back = (more: Partial<Parameters<typeof toGoOnWith>[2]> = {}) => toGoOnWith('eva', 'a1', { draft: saved, entry: 'e2', loaded: false, ...more })

beforeEach(() => sessionStorage.clear())
afterEach(() => void vi.restoreAllMocks())

it('brings back what was not saved, for the same person and the same automation only', () => {
  expect(back()).toBeNull()
  expect(keep('eva', 'a1', work())).toBe(true)
  expect(back()).toEqual({ definition: drawing('new'), outdated: false })
  expect(toGoOnWith('tom', 'a1', { draft: saved, entry: 'e2', loaded: false })).toBeNull()
  expect(toGoOnWith('eva', 'a2', { draft: saved, entry: 'e2', loaded: false })).toBeNull()
  forget('eva', 'a1')
  expect(back()).toBeNull()
})

it('has nothing to bring back when it is what was saved', () => {
  keep('eva', 'a1', work('saved'))
  expect(back()).toBeNull()
})

it('says when somebody saved the draft meanwhile', () => {
  keep('eva', 'a1', work('new', 2))
  expect(back()?.outdated).toBe(true)
  // A draft that was never saved has no number.
  keep('eva', 'a1', work('new', null))
  expect(back()?.outdated).toBe(true)
  expect(back({ draft: { ...saved, version: null } })?.outdated).toBe(false)
})

it('gives way to something that was loaded into the draft later, but not to the same page after a reload', () => {
  keep('eva', 'a1', work('new', 3, 'e1'))
  expect(back({ loaded: true, entry: 'e2' })).toBeNull()
  expect(back({ loaded: true, entry: 'e1' })?.definition).toEqual(drawing('new'))
})

it('leaves nothing for the next person after a sign-out', () => {
  keep('eva', 'a1', work())
  keep('eva', 'a2', work())
  sessionStorage.setItem('something else', 'stays')
  forgetAll()
  expect(Object.keys(sessionStorage)).toEqual(['something else'])
})

it('never breaks the page', () => {
  sessionStorage.setItem('studio.unsaved:eva:a1', '{"definition": ')
  expect(back()).toBeNull()
  sessionStorage.setItem('studio.unsaved:eva:a1', '{"definition": {"schemaVersion": "0.9", "nodes": []}}')
  expect(back()).toBeNull()
  keep('eva', 'a1', work())
  vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
    throw new DOMException('full', 'QuotaExceededError')
  })
  // An older state would look like the newest one, so none is kept.
  expect(keep('eva', 'a1', work('newer'))).toBe(false)
  expect(back()).toBeNull()
  vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
    throw new DOMException('forbidden', 'SecurityError')
  })
  expect(back()).toBeNull()
})
