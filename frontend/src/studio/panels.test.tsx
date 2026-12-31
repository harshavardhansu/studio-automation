import { MantineProvider, Pagination } from '@mantine/core'
import { fireEvent, render, screen } from '@testing-library/react'
import { useState } from 'react'
import { expect, it, vi } from 'vitest'
import { theme } from '../theme'
import { leadTo } from './model'
import { NextActivities, Palette, WorkflowProperties } from './panels'
import type { ActivitySpec, WorkflowDefinition } from './types'

const base = { category: 'Flow', description: '', dynamicPorts: null, fields: [], runtime: 'EXECUTABLE', runtimeNote: null, supportsRetry: false, supportsTimeout: false } as const
const next = { name: 'next', label: 'Next', kind: 'FLOW' } as const
const log = { ...base, type: 'log', label: 'Log', ports: [next] } as unknown as ActivitySpec
const question = { ...base, type: 'if', label: 'If / else', ports: [{ ...next, name: 'true', label: 'True' }, { ...next, name: 'false', label: 'False' }] } as unknown as ActivitySpec
const definition = {
  schemaVersion: '1.0',
  nodes: [{ id: 'start', type: 'start' }, { id: 'ask', type: 'if' }, { id: 'yes', type: 'log', label: 'Accepted' }, { id: 'end', type: 'end' }],
  connections: [{ source: 'ask', sourcePort: 'true', target: 'yes' }],
} as unknown as WorkflowDefinition
const show = (element: React.ReactNode) => render(<MantineProvider theme={theme}>{element}</MantineProvider>)

it('adds an activity with the keyboard, but not to a published version', () => {
  const onAdd = vi.fn()
  const { rerender } = show(<Palette activities={[log]} readOnly={false} onAdd={onAdd} />)
  const card = screen.getByRole('button', { name: 'Add Log' })
  expect(card.tabIndex).toBe(0)
  fireEvent.keyDown(card, { key: 'Enter' })
  fireEvent.keyDown(card, { key: ' ' })
  fireEvent.keyDown(card, { key: 'a' })
  expect(onAdd.mock.calls).toEqual([['log'], ['log']])
  rerender(<MantineProvider theme={theme}><Palette activities={[log]} readOnly onAdd={onAdd} /></MantineProvider>)
  fireEvent.keyDown(screen.getByRole('button', { name: 'Add Log' }), { key: 'Enter' })
  expect(onAdd).toHaveBeenCalledTimes(2)
})

it('shows where each output leads, and leads it somewhere else', () => {
  const onLead = vi.fn()
  show(<NextActivities node={definition.nodes[1]} spec={question} ctx={{ definition, readOnly: false, roles: [] }} onLead={onLead} />)
  expect((screen.getByRole('combobox', { name: 'True goes on to' }) as HTMLInputElement).value).toBe('Accepted (yes)')
  const open = screen.getByRole('combobox', { name: 'False goes on to' })
  expect((open as HTMLInputElement).value).toBe('')
  fireEvent.click(open)
  // Neither the activity itself nor the start can follow.
  expect(screen.getAllByRole('option', { hidden: true }).map((o) => o.textContent)).not.toContain('start')
  fireEvent.click(screen.getAllByRole('option', { name: 'end', hidden: true }).at(-1)!)
  expect(onLead).toHaveBeenCalledWith('false', 'end')
})

it('keeps one connection for each output', () => {
  const moved = leadTo(definition, 'ask', 'true', 'end')
  expect(moved.connections).toEqual([{ source: 'ask', sourcePort: 'true', target: 'end' }])
  expect(leadTo(moved, 'ask', 'true', null).connections).toEqual([])
  expect(leadTo(definition, 'ask', 'false', null).connections).toEqual(definition.connections)
})

it('names the buttons that only show an arrow', () => {
  show(<Pagination total={3} />)
  for (const name of ['Previous page', 'Next page', 'Page 2']) expect(screen.getByRole('button', { name })).toBeTruthy()
})

function Properties({ start }: { start: Partial<WorkflowDefinition> }) {
  const [d, setD] = useState({ ...definition, ...start } as WorkflowDefinition)
  return (
    <>
      <WorkflowProperties definition={d} issues={[]} readOnly={false} roles={null} onChange={(patch) => setD({ ...d, ...patch })} />
      <output>{JSON.stringify(d.arguments)}</output>
    </>
  )
}

it("shows every argument's own default value, also after another one is removed", () => {
  const argument = { direction: 'IN', type: 'STRING', required: false } as const
  show(<Properties start={{ arguments: [{ ...argument, name: 'city', defaultValue: 'Pune' }, { ...argument, name: 'country', defaultValue: 'India' }] }} />)
  const values = () => screen.getAllByLabelText<HTMLInputElement>('Default value').map((i) => i.value)
  fireEvent.change(screen.getAllByLabelText('Default value')[0], { target: { value: 'Delhi' } })
  expect(values()).toEqual(['Delhi', 'India'])
  fireEvent.click(screen.getAllByRole('button', { name: 'Remove' })[0])
  expect(values()).toEqual(['India'])
})

it('keeps the default value when the type of an argument changes', async () => {
  show(<Properties start={{ arguments: [{ name: 'limit', direction: 'IN', type: 'STRING', required: false, defaultValue: '10' }] }} />)
  fireEvent.click(screen.getByRole('combobox', { name: 'Type' }))
  fireEvent.click(await screen.findByRole('option', { name: 'INTEGER', hidden: true }))
  expect(JSON.parse(screen.getByRole('status').textContent!)).toMatchObject([{ type: 'INTEGER', defaultValue: 10 }])
  expect(screen.getByLabelText<HTMLInputElement>('Default value').value).toBe('10')
})
