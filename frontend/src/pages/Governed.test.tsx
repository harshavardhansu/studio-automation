import { MantineProvider } from '@mantine/core'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { Release, ReleaseDetail } from '../api/governance'
import type { Insights, Totals } from '../api/insights'
import { ReleaseModal } from '../components/releases'
import { InsightsPage } from './InsightsPage'

vi.mock('react-oidc-context', () => ({ useAuth: () => ({ user: { access_token: 'token' }, signinRedirect: vi.fn() }) }))

const release: Release = {
  id: 'r1', workspaceId: 'w', automationId: 'a', automationName: 'Payments', versionNumber: 3, changeNotes: '', environmentId: 'e', environmentName: 'Production',
  status: 'REQUESTED', notes: 'New bank format', moveTriggers: true, moved: [], approvalsRequired: 2, decisions: [], replacesId: null, replacesVersion: null,
  requestedBy: 'dev@test', publishedBy: 'dev@test', requestedAt: '2026-12-24T08:00:00Z', activatedAt: null, endedAt: null, endedBy: null, endReason: '',
  allowedActions: ['APPROVE', 'REJECT', 'CANCEL'],
}
const none: Totals = { executions: 0, succeeded: 0, failed: 0, unclear: 0, cancelled: 0, open: 0, successRate: null, runMedian: null, runP95: null, waitMedian: null, waitP95: null, workerSeconds: 0, aiCost: null, aiAnswersWithoutPrice: 0 }
const insights: Insights = {
  firstDay: '2026-12-22', lastDay: '2026-12-24', timeZone: 'UTC', totals: { ...none, executions: 5, succeeded: 3, failed: 1, unclear: 1, successRate: 60, runMedian: 12 },
  before: { ...none, executions: 2, succeeded: 2, successRate: 100 }, itemsDone: 0,
  days: ['22', '23', '24'].map((d, i) => ({ day: `2026-12-${d}`, succeeded: i, failed: i === 2 ? 1 : 0, unclear: i === 2 ? 1 : 0, cancelled: 0, open: 0 })),
  automations: [{ ...none, executions: 5, automationId: 'a', name: 'Payments', workspaceId: 'w', itemsDone: 0, cost: null }],
  failures: [], queues: [], workers: null, workersMeasuredSince: null, levels: [], rates: null, cost: null, estimates: [], migration: null,
}
const sent: { url: string; body: unknown }[] = []

beforeEach(() => {
  sent.length = 0
  vi.stubGlobal('fetch', vi.fn(async (url: string, options?: RequestInit) => {
    if (options?.method === 'POST') sent.push({ url, body: JSON.parse(String(options.body)) })
    const answer = url.includes('/insights?') ? insights : url.endsWith('/releases/r1') ? ({ release, includes: [{ automationId: 'b', name: 'Lookup', versionNumber: 2 }], approvers: ['boss@test'] } satisfies ReleaseDetail)
      : url.endsWith('/me/access') ? { tenantId: 't1', tenantWide: ['insight:read'], workspaces: {} } : url.includes('/automations') ? { items: [], page: 0, size: 200, totalItems: 0 } : options?.method === 'POST' ? { ...release, status: 'REJECTED' } : []
    return new Response(JSON.stringify(answer))
  }))
})
afterEach(cleanup)

function show(element: React.ReactNode) {
  render(
    <MantineProvider>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter initialEntries={['/t/t1/x?days=7']}>
          <Routes>
            <Route path="/t/:tenantId/x" element={element} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>
    </MantineProvider>,
  )
}

it('says who may approve a release, and wants a reason for a rejection', async () => {
  show(<ReleaseModal tenantId="t1" releaseId="r1" onClose={() => {}} />)
  expect(await screen.findByText(/0 of 2 approval\(s\) given.*boss@test/)).toBeTruthy()
  expect(screen.getByText('Lookup v2')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Reject' }))
  const button = await screen.findByRole('button', { name: 'Reject' })
  expect(button.hasAttribute('disabled')).toBe(true)
  fireEvent.change(screen.getByRole('textbox'), { target: { value: 'No test evidence' } })
  fireEvent.click(screen.getByRole('button', { name: 'Reject' }))
  await waitFor(() => expect(sent).toEqual([{ url: '/api/v1/tenants/t1/releases/r1/decision', body: { approved: false, comment: 'No test evidence' } }]))
})

it('shows measured figures and says what is unknown instead of zero', async () => {
  show(<InsightsPage />)
  expect(await screen.findByText('60 %')).toBeTruthy()
  expect(screen.getByText(/^-40 vs\. the period before$/)).toBeTruthy()
  expect(screen.getByText('Unknown, because nobody has entered cost rates yet.')).toBeTruthy()
  expect(screen.getByText('None, because nobody has entered what an automation saves.')).toBeTruthy()
  expect(screen.queryByRole('button', { name: 'Cost rates' })).toBeNull()
})

it('gives every value of the chart in the table and to a screen reader', async () => {
  show(<InsightsPage />)
  const column = await screen.findByRole('img', { name: /24.*: Succeeded 2, Failed 1, Unclear outcome 1, Cancelled or not finished 0/ })
  fireEvent.focus(column)
  expect(screen.getAllByText('Unclear outcome')).toHaveLength(2)
  fireEvent.click(screen.getByRole('button', { name: 'Show as table' }))
  expect(await screen.findByRole('columnheader', { name: 'Unclear outcome' })).toBeTruthy()
})
