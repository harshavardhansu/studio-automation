import { MantineProvider } from '@mantine/core'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, cleanup, render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { ExecutionDetailPage } from './ExecutionDetailPage'

vi.mock('react-oidc-context', () => ({ useAuth: () => ({ user: { access_token: 'token' }, signinRedirect: vi.fn() }) }))

const execution = (status: string) => ({
  id: 'e1', automationId: 'a1', automationName: 'Order check', workspaceId: 'w1', versionNumber: 1, environmentId: null, environmentName: null, status, triggerType: 'MANUAL', priority: 50, paused: false,
  inputs: {}, outputs: null, error: null, createdAt: '2026-12-29T08:00:00Z', startedAt: '2026-12-29T08:00:00Z', endedAt: status === 'SUCCEEDED' ? '2026-12-29T08:00:09Z' : null, updatedAt: '2026-12-29T08:00:00Z',
  replays: 1, holdReason: null, purgedAt: null, durationMillis: null, allowedActions: [], traceParent: null,
})
const step = (status: string) => ({ seq: 1, key: 'ask', depth: 0, workflow: 'Order check', nodeId: 'ask', nodeType: 'humanApproval', label: 'Ask the manager', status, context: '', port: null, detail: '', variables: {}, error: null, durationMicros: 5, startedAt: '2026-12-29T08:00:00Z', updatedAt: '2026-12-29T08:00:00Z' })

beforeEach(() => void vi.useFakeTimers({ shouldAdvanceTime: true }))
afterEach(() => {
  cleanup()
  vi.useRealTimers()
})

const show = () =>
  render(
    <MantineProvider>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter initialEntries={['/t/t1/executions/e1']}>
          <Routes>
            <Route path="/t/:tenantId/executions/:executionId" element={<ExecutionDetailPage />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>
    </MantineProvider>,
  )

it('shows the last steps although the run ended just after they were asked for', async () => {
  let over = false
  const asked: string[] = []
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    const path = String(url).split('/tenants/t1')[1]
    asked.push(path)
    const answer = path === '/me/access' ? { tenantId: 't1', tenantWide: ['execution:read'], workspaces: {} }
      : path.endsWith('/steps') ? [step(over ? 'COMPLETED' : 'WAITING')]
      : path === '/executions/e1' ? { execution: execution(over ? 'SUCCEEDED' : 'WAITING_FOR_APPROVAL'), transitions: [], waits: [] } : []
    // The run ends between the two questions.
    if (path.endsWith('/steps')) over = true
    return new Response(JSON.stringify(answer))
  }))
  show()
  expect(await screen.findByText('WAITING')).toBeTruthy()
  await act(() => vi.advanceTimersByTimeAsync(9000))
  expect(screen.getByText('SUCCEEDED')).toBeTruthy()
  expect(screen.getByText('COMPLETED')).toBeTruthy()
  // Then there is nothing more to ask.
  const before = asked.filter((path) => path.startsWith('/executions/e1')).length
  await act(() => vi.advanceTimersByTimeAsync(9000))
  expect(asked.filter((path) => path.startsWith('/executions/e1'))).toHaveLength(before)
})

it.each(['the run', 'its steps'])('does not ask for ever when %s cannot be read', async (what) => {
  const asked: string[] = []
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    const path = String(url).split('/tenants/t1')[1]
    asked.push(path)
    if (path === '/me/access') return new Response(JSON.stringify({ tenantId: 't1', tenantWide: ['execution:read'], workspaces: {} }))
    if (path === '/executions/e1' && what !== 'the run') return new Response(JSON.stringify({ execution: execution('SUCCEEDED'), transitions: [], waits: [] }))
    return new Response(JSON.stringify({ detail: 'It was not found.' }), { status: 404 })
  }))
  show()
  expect((await screen.findAllByText('It was not found.')).length).toBeGreaterThan(0)
  await act(() => vi.advanceTimersByTimeAsync(9000))
  expect(asked.filter((path) => path.endsWith('/steps'))).toHaveLength(1)
})
