import { MantineProvider } from '@mantine/core'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { ConfigurationPage } from './ConfigurationPage'

vi.mock('react-oidc-context', () => ({ useAuth: () => ({ user: { access_token: 'token' }, signinRedirect: vi.fn() }) }))

const entry = (key: string, value: unknown) => ({ id: key, key, environmentId: null, value, description: '', updatedAt: '2026-12-29T08:00:00Z', updatedByEmail: 'admin@test', version: 4 })
const sent: Record<string, unknown>[] = []

beforeEach(async () => {
  sent.length = 0
  vi.stubGlobal('fetch', vi.fn(async (url: string, options?: RequestInit) => {
    const path = url.split('/tenants/t1')[1]
    if (options?.method === 'PUT') sent.push(JSON.parse(String(options.body)))
    const answer = path === '/me/access' ? { tenantId: 't1', tenantWide: ['config:read', 'config:manage'], workspaces: {} }
      : path === '/configuration' && options?.method !== 'PUT' ? [entry('company.name', 'Acme'), entry('approval.limit', 1000), entry('countries', ['IN', 'DE'])] : entry('x', 'y')
    return new Response(JSON.stringify(answer))
  }))
  render(
    <MantineProvider>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter initialEntries={['/t/t1/configuration']}>
          <Routes>
            <Route path="/t/:tenantId/configuration" element={<ConfigurationPage />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>
    </MantineProvider>,
  )
  await screen.findByText('Acme')
})
afterEach(cleanup)

const type = async (name: RegExp, value: string) => fireEvent.change(await screen.findByLabelText(name), { target: { value } })
const save = () => screen.getByRole<HTMLButtonElement>('button', { name: 'Save' })
const kind = async (name: string) => {
  fireEvent.click(await screen.findByRole('combobox', { name: 'Kind of value' }))
  fireEvent.click(await screen.findByRole('option', { name, hidden: true }))
}

it('takes a text without quotation marks and a number as a number', async () => {
  fireEvent.click(await screen.findByRole('button', { name: 'New entry' }))
  await type(/^Key/, 'portal.address')
  expect(save().disabled).toBe(true)
  await type(/^Value/, 'https://portal.example')
  fireEvent.click(save())
  await waitFor(() => expect(sent).toHaveLength(1))
  expect(sent[0]).toMatchObject({ key: 'portal.address', value: 'https://portal.example', version: null })
})

it.each([
  ['Number', '1000.5', 1000.5, 'ten', 'Enter a number, with a point for the decimals: 1234.50'],
  ['List or object (JSON)', '{"a": 1}', { a: 1 }, '{"a": ', 'Enter valid JSON, for example [1, 2] or {"a": 1}.'],
])('checks a value of the kind %s', async (name, good, value, bad, message) => {
  fireEvent.click(await screen.findByRole('button', { name: 'New entry' }))
  await type(/^Key/, 'a.b')
  await kind(name)
  await type(/^Value/, bad)
  expect(await screen.findByText(message)).toBeTruthy()
  expect(save().disabled).toBe(true)
  await type(/^Value/, good)
  fireEvent.click(save())
  await waitFor(() => expect(sent).toHaveLength(1))
  expect(sent[0].value).toEqual(value)
})

it('keeps the kind of an entry that is changed', async () => {
  fireEvent.click(await screen.findByRole('button', { name: 'Edit approval.limit' }))
  await type(/^Value/, '2000')
  fireEvent.click(save())
  await waitFor(() => expect(sent).toHaveLength(1))
  expect(sent[0]).toMatchObject({ key: 'approval.limit', value: 2000, version: 4 })
})
