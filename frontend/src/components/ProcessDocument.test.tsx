import { MantineProvider } from '@mantine/core'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { StoredDocument } from '../api/types'
import { ProcessModal } from './ProcessDocument'

vi.mock('react-oidc-context', () => ({ useAuth: () => ({ user: { access_token: 'token' }, signinRedirect: vi.fn() }) }))

const input = (name: string, required = true) => ({ name, direction: 'IN', type: 'STRING', required })
const ARGUMENTS: Record<string, unknown[]> = { reads: [input('document'), input('note', false)], more: [input('document'), input('supplier')], other: [input('supplier')] }
let environmentRequired = false
const sent: unknown[] = []

beforeEach(() => {
  sent.length = 0
  environmentRequired = false
  vi.stubGlobal('fetch', vi.fn(async (url: string, options?: RequestInit) => {
    const path = url.split('/tenants/t1')[1]
    if (options?.method === 'POST') sent.push(JSON.parse(String(options.body)))
    const automation = path.split('/')[2]
    const answer = path.startsWith('/automations?') ? { items: Object.keys(ARGUMENTS).map((id) => ({ id, name: `Automation ${id}`, workspaceId: 'w1', status: 'ACTIVE', latestVersion: 1 })) }
      : path.endsWith('/versions') ? [{ id: 'v1', versionNumber: 1, status: 'PUBLISHED' }] : path.includes('/versions/') ? { definition: { arguments: ARGUMENTS[automation] } }
        : path === '/execution-policy' ? { environmentRequired } : path === '/environments' ? [{ id: 'e1', name: 'Test', status: 'ACTIVE' }] : { id: 'x1' }
    return new Response(JSON.stringify(answer))
  }))
})
afterEach(cleanup)

const show = () =>
  render(
    <MantineProvider>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter>
          <ProcessModal tenantId="t1" document={{ id: 'd1', name: 'invoice.pdf', workspaceId: 'w1' } as StoredDocument} onClose={() => {}} />
        </MemoryRouter>
      </QueryClientProvider>
    </MantineProvider>,
  )
const choose = async (list: RegExp, option: string) => {
  const box = await screen.findByRole('combobox', { name: list })
  await waitFor(() => {
    if (box.getAttribute('aria-expanded') !== 'true') fireEvent.click(box)
    expect(screen.getByRole('option', { name: option, hidden: true })).toBeTruthy()
  })
  fireEvent.click(screen.getByRole('option', { name: option, hidden: true }))
}
const start = () => screen.getByRole<HTMLButtonElement>('button', { name: 'Start' })

it('starts an automation for a document that is there already', async () => {
  show()
  expect(start().disabled).toBe(true)
  await choose(/^Process it with/, 'Automation reads')
  await waitFor(() => expect(start().disabled).toBe(false))
  fireEvent.click(start())
  await waitFor(() => expect(sent).toEqual([{ automationId: 'reads', environmentId: null, inputs: { document: 'd1' } }]))
})

it.each([['Automation other', 'Its newest version has no input named document.'], ['Automation more', 'It also needs supplier. Start it on its own page.']])('does not start %s', async (name, reason) => {
  show()
  await choose(/^Process it with/, name)
  expect(await screen.findByText(reason)).toBeTruthy()
  expect(start().disabled).toBe(true)
})

it('asks for an environment where one is needed', async () => {
  environmentRequired = true
  show()
  await choose(/^Process it with/, 'Automation reads')
  await waitFor(() => expect(screen.getByRole('combobox', { name: /^Environment/ }).getAttribute('placeholder')).toBe('Choose one'))
  expect(start().disabled).toBe(true)
  await choose(/^Environment/, 'Test')
  await waitFor(() => expect(start().disabled).toBe(false))
  fireEvent.click(start())
  await waitFor(() => expect(sent).toEqual([{ automationId: 'reads', environmentId: 'e1', inputs: { document: 'd1' } }]))
})
