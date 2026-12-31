import { MantineProvider } from '@mantine/core'
import { notifications, Notifications } from '@mantine/notifications'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { createMemoryRouter, RouterProvider } from 'react-router'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { StudioPage } from './StudioPage'
import type { WorkflowDefinition } from './types'
import { keep } from './unsaved'

vi.mock('react-oidc-context', () => ({ useAuth: () => ({ user: { access_token: 'token' }, signinRedirect: vi.fn() }) }))

const next = { name: 'next', label: 'Next', kind: 'FLOW' }
const activity = (type: string, label: string, ports = [next]) => ({ type, label, category: 'Flow', description: '', ports, dynamicPorts: null, fields: [], runtime: 'EXECUTABLE', runtimeNote: null, supportsRetry: false, supportsTimeout: false })
const drawing = (...labels: string[]) =>
  ({
    schemaVersion: '1.0', arguments: [], variables: [], parameters: [], layout: {},
    nodes: [{ id: 'start', type: 'start', label: 'Start', config: {} }, ...labels.map((label, i) => ({ id: `log${i + 1}`, type: 'log', label, config: {} }))], connections: [],
  }) as unknown as WorkflowDefinition
const automation = { id: 'a1', workspaceId: 'w1', name: 'Order check', status: 'ACTIVE' }
const sent: { version?: number }[] = []

beforeEach(() => {
  sessionStorage.clear()
  sent.length = 0
  vi.stubGlobal('fetch', vi.fn(async (url: string, options?: RequestInit) => {
    const path = String(url).replace('/api/v1', '').replace('/tenants/t1', '')
    const draft = (version: number, definition = drawing()) => ({ automationId: 'a1', saved: true, definition, definitionHash: `h${version}`, version, latestVersion: null, latestVersionHash: null, issues: [] })
    if (options?.method === 'PUT') {
      const body = JSON.parse(String(options.body)) as { version: number; definition: WorkflowDefinition }
      sent.push(body)
      return new Response(JSON.stringify(draft(body.version + 1, body.definition)))
    }
    return new Response(JSON.stringify(
      path === '/me' ? { id: 'eva', email: 'eva@test', tenants: [] }
      : path === '/me/access' ? { tenantId: 't1', tenantWide: ['automation:read', 'automation:manage'], workspaces: {} }
      : path === '/automations/a1' ? automation
      : path === '/studio/catalog' ? { schemaVersion: '1.0', activities: [activity('start', 'Start'), activity('log', 'Log')], dataTypes: [], limits: {} }
      : path === '/automations/a1/workflow' ? draft(3) : []))
  }))
})
afterEach(() => {
  notifications.clean()
  cleanup()
})

const stored = () => sessionStorage.getItem('studio.unsaved:eva:a1')
async function open() {
  const router = createMemoryRouter(
    [{ path: '/t/:tenantId/automations/:automationId/studio', element: <StudioPage /> }, { path: '/t/:tenantId/automations', element: <p>All automations</p> }],
    { initialEntries: ['/t/t1/automations/a1/studio'] },
  )
  // The frame of the page asks for these two before it shows anything.
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } })
  client.setQueryData(['me'], { id: 'eva', email: 'eva@test', tenants: [] })
  client.setQueryData(['tenant', 't1', 'access'], { tenantId: 't1', tenantWide: ['automation:read', 'automation:manage'], workspaces: {} })
  render(
    <MantineProvider env="test">
      <Notifications />
      <QueryClientProvider client={client}>
        <RouterProvider router={router} />
      </QueryClientProvider>
    </MantineProvider>,
  )
  await screen.findByTestId('palette-log')
}
const button = (name: string) => screen.getByRole('button', { name })

it('keeps every change in this tab until it is saved', async () => {
  await open()
  expect(stored()).toBeNull()
  fireEvent.doubleClick(screen.getByTestId('palette-log'))
  await screen.findByText('Unsaved changes')
  expect(JSON.parse(stored()!)).toMatchObject({ draftVersion: 3, definition: { nodes: [{ id: 'start' }, { id: 'log1' }] } })
  fireEvent.click(button('Save'))
  await screen.findByText('Saved')
  expect(stored()).toBeNull()
})

it('brings unsaved work back, and leads to the saved draft with Undo', async () => {
  keep('eva', 'a1', { definition: drawing('Mine'), draftVersion: 3, entry: 'before' })
  await open()
  expect(await screen.findByText('Unsaved changes')).toBeTruthy()
  expect(screen.getByText(/that were not saved are back/)).toBeTruthy()
  expect(screen.getByText('Mine')).toBeTruthy()
  fireEvent.click(button('Undo'))
  await screen.findByText('Saved')
  expect(screen.queryByText('Mine')).toBeNull()
  expect(stored()).toBeNull()
})

it.each([
  ['My changes', 'Unsaved changes', 1],
  ['The saved draft', 'Saved', 0],
])('asks which one goes on when the draft was saved meanwhile: %s', async (answer, state, mine) => {
  keep('eva', 'a1', { definition: drawing('Mine'), draftVersion: 2, entry: 'before' })
  await open()
  expect(await screen.findByText('This draft was saved meanwhile')).toBeTruthy()
  // Until somebody decides, nothing is thrown away.
  expect(JSON.parse(stored()!)).toMatchObject({ draftVersion: 2 })
  fireEvent.click(button(answer))
  expect(await screen.findByText(state)).toBeTruthy()
  expect(screen.queryAllByText('Mine')).toHaveLength(mine)
  if (!mine) return
  // It takes the place of the saved one, without a conflict that nobody could solve.
  fireEvent.click(button('Save'))
  await waitFor(() => expect(sent).toHaveLength(1))
  expect(sent[0].version).toBe(3)
})

it('forgets what somebody discards', async () => {
  await open()
  fireEvent.doubleClick(screen.getByTestId('palette-log'))
  await screen.findByText('Unsaved changes')
  fireEvent.click(screen.getByRole('link', { name: 'Automations' }))
  fireEvent.click(await screen.findByRole('button', { name: 'Discard changes' }))
  await screen.findByText('All automations')
  expect(stored()).toBeNull()
})
