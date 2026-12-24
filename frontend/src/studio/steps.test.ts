import { describe, expect, it } from 'vitest'
import activities from '../../../backend-py/studio/workflow/activities.json'
import { nodeSummary, STEP_ACTIONS } from './model'

describe('step editors', () => {
  it('offers an editor for every step field of the catalog', () => {
    const kinds = activities.flatMap((a) => a.fields.map((f) => f.kind)).filter((k) => k.endsWith('_STEPS'))
    expect(kinds.sort()).toEqual(Object.keys(STEP_ACTIONS).sort())
  })

  it('asks only for what a step needs', () => {
    expect(STEP_ACTIONS.BROWSER_STEPS.fillSecret).toEqual({ selector: true, name: 'secret' })
    expect(STEP_ACTIONS.DESKTOP_STEPS.press).toEqual({ value: true })
    expect(STEP_ACTIONS.DESKTOP_STEPS.goto).toBeUndefined()
    expect(STEP_ACTIONS.BROWSER_STEPS.close).toEqual({})
    expect(STEP_ACTIONS.BROWSER_STEPS.isVisible).toEqual({ selector: true, value: true, name: 'result' })
  })

  it('summarizes desktop activities', () => {
    const config = { application: 'erp', steps: [{ action: 'screenshot' }] }
    expect(nodeSummary({ id: 'n', type: 'desktopActions', label: '', config })).toBe('1 step · erp')
  })

  it('names the open browser an activity goes on in, and what is still to be done', () => {
    expect(nodeSummary({ id: 'n', type: 'browserActions', label: '', config: { session: 'portal', steps: [] } })).toBe('0 steps · in portal')
    expect(nodeSummary({ id: 'n', type: 'openPoint', label: '', config: { note: 'Set the folder' } })).toBe('Set the folder')
  })
})
