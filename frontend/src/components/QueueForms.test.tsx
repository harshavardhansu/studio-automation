import { MantineProvider } from '@mantine/core'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { AddItemForm, emptyQueue, QueueForm } from './QueueForms'

vi.mock('react-oidc-context', () => ({ useAuth: () => ({ user: { access_token: 'token' }, signinRedirect: vi.fn() }) }))

const input = (name: string, type: string, required = true) => ({ name, direction: 'IN' as const, type: type as 'STRING', required })
const ARGUMENTS: Record<string, unknown[]> = {
  one: [input('order', 'OBJECT'), input('note', 'STRING', false), { ...input('done', 'BOOLEAN'), direction: 'OUT' }],
  two: [input('supplier', 'STRING'), input('amount', 'NUMBER')],
  none: [],
}
const saved = vi.fn()

beforeEach(() => {
  saved.mockReset()
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    const path = url.split('/tenants/t1')[1]
    const automation = path.split('/')[2]
    const answer = path.startsWith('/automations?') ? { items: Object.keys(ARGUMENTS).map((id) => ({ id, name: `Automation ${id}`, status: 'ACTIVE' })) }
      : path.endsWith('/versions') ? [{ id: 'v1', versionNumber: 1, status: 'PUBLISHED', definitionHash: 'h' }, { id: 'v2', versionNumber: 2, status: 'PUBLISHED', definitionHash: 'i' }]
        : path.includes('/versions/') ? { definition: { arguments: ARGUMENTS[automation] } } : []
    return new Response(JSON.stringify(answer))
  }))
})
afterEach(cleanup)

const show = (form: ReactNode) =>
  render(
    <MantineProvider>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter>{form}</MemoryRouter>
      </QueryClientProvider>
    </MantineProvider>,
  )
const type = (name: RegExp, value: string) => fireEvent.change(screen.getByLabelText(name), { target: { value } })
const button = (name: string) => screen.getByRole<HTMLButtonElement>('button', { name })
const automation = async (name: string) => {
  const box = screen.getByRole('combobox', { name: /^Automation/ })
  await waitFor(() => {
    if (box.getAttribute('aria-expanded') !== 'true') fireEvent.click(box)
    expect(screen.getByRole('option', { name, hidden: true })).toBeTruthy()
  })
  fireEvent.click(screen.getByRole('option', { name, hidden: true }))
}

it('suggests the newest version and the input that gets the items', async () => {
  show(<QueueForm tenantId="t1" initial={emptyQueue} submitting={false} onSubmit={saved} onCancel={() => {}} />)
  type(/^Name/, 'Orders')
  await automation('Automation one')
  await waitFor(() => expect(button('Save').disabled).toBe(false))
  fireEvent.click(button('Save'))
  expect(saved).toHaveBeenCalledWith(expect.objectContaining({ name: 'Orders', automationId: 'one', versionNumber: 2, itemArgument: 'order' }))
})

it('says why an automation cannot work on a queue', async () => {
  show(<QueueForm tenantId="t1" initial={{ ...emptyQueue, name: 'Orders', automationId: 'two' }} submitting={false} onSubmit={saved} onCancel={() => {}} />)
  expect(await screen.findByText('This automation needs supplier and amount. A queue can fill only one input.')).toBeTruthy()
  expect(button('Save').disabled).toBe(true)
  await automation('Automation none')
  expect(await screen.findByText('This automation has no input that could take an item.')).toBeTruthy()
  expect(button('Save').disabled).toBe(true)
})

it('takes a plain value as it is typed', () => {
  show(<AddItemForm argument={input('supplier', 'STRING')} submitting={false} onSubmit={saved} onCancel={() => {}} />)
  expect(button('Add item').disabled).toBe(true)
  type(/^supplier/, '4711')
  fireEvent.click(button('Add item'))
  expect(saved).toHaveBeenCalledWith({ reference: '', payload: '4711', priority: 50 })
})

it('takes an object as JSON', () => {
  show(<AddItemForm argument={input('order', 'OBJECT')} submitting={false} onSubmit={saved} onCancel={() => {}} />)
  type(/^Data of the item/, '[1, 2]')
  expect(screen.getByText('Enter an object, for example {"a": 1}.')).toBeTruthy()
  expect(button('Add item').disabled).toBe(true)
  type(/^Data of the item/, '{"supplier": "Acme"}')
  fireEvent.click(button('Add item'))
  expect(saved).toHaveBeenCalledWith({ reference: '', payload: { supplier: 'Acme' }, priority: 50 })
})
