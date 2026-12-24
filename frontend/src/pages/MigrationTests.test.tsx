import { MantineProvider } from '@mantine/core'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { recordingTemplate, type MigrationBotDetail } from '../api/migration'
import { MigrationTests } from './MigrationTests'

vi.mock('react-oidc-context', () => ({ useAuth: () => ({ user: { access_token: 'token' }, signinRedirect: vi.fn() }) }))

const detail = {
  bot: { id: 'b1', versionNumber: 2 },
  inputs: { customer: 'STRING', amount: 'NUMBER' },
  outputs: { net: 'NUMBER' },
} as unknown as MigrationBotDetail
const run = { id: 'r1', versionNumber: 2, executionId: 'e1', passed: false, expected: { status: 'SUCCEEDED' }, differences: [{ what: 'output net', expected: 170, actual: 180 }] }
const cases = [
  { id: 'c1', name: 'Large', origin: 'SPECIFICATION', inputs: { amount: 200 }, expected: { status: 'SUCCEEDED', outputs: { net: 170 }, contains: {}, error: '', maxSeconds: null }, active: true, agreedBy: null, version: 3, lastRun: run },
  { id: 'c2', name: 'Empty name', origin: 'GENERATED', inputs: { customer: '' }, expected: null, active: true, agreedBy: null, version: 0, lastRun: null },
  { id: 'c3', name: 'Defaults', origin: 'GENERATED', inputs: {}, expected: null, active: true, agreedBy: null, version: 0, lastRun: { ...run, id: 'r2', expected: null } },
]
const sent: { method: string; url: string; body: unknown }[] = []

beforeEach(() => {
  sent.length = 0
  vi.stubGlobal('fetch', vi.fn(async (url: string, options?: RequestInit) => {
    if (options?.method && options.method !== 'GET') sent.push({ method: options.method, url, body: options.body ? JSON.parse(String(options.body)) : null })
    const environments = [{ id: 'p', name: 'Live', type: 'PRODUCTION', status: 'ACTIVE' }, { id: 't', name: 'Test', type: 'TEST', status: 'ACTIVE' }]
    return new Response(JSON.stringify(url.endsWith('/environments') ? environments : url.endsWith('/tests') && !options?.body ? cases : { added: 1, started: 1 }))
  }))
  render(
    <MantineProvider>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter initialEntries={['/t/t1/x']}>
          <Routes>
            <Route path="/t/:tenantId/x" element={<MigrationTests detail={detail} canManage canAccept />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>
    </MantineProvider>,
  )
})
afterEach(cleanup)

it('shows where the migrated workflow differs and what is not known yet', async () => {
  expect(await screen.findByText('output net: expected 170, got 180')).toBeTruthy()
  expect(screen.getByText('different')).toBeTruthy()
  expect(screen.getAllByText('not known yet')).toHaveLength(2)
  expect(screen.getByText('not compared')).toBeTruthy()
  expect(screen.getByText('customer = empty')).toBeTruthy()
})

it('sends typed values, and compares only the outputs that were entered', async () => {
  fireEvent.click(await screen.findByLabelText('Change Empty name'))
  fireEvent.click(await screen.findByLabelText('The result of the original bot is known'))
  const save = screen.getByRole('button', { name: 'Save' })
  fireEvent.change(screen.getByLabelText('net (number)'), { target: { value: 'many' } })
  expect(save.hasAttribute('disabled')).toBe(true)
  fireEvent.change(screen.getByLabelText('net (number)'), { target: { value: '12.5' } })
  fireEvent.click(save)
  await waitFor(() => expect(sent).toHaveLength(1))
  expect(sent[0]).toEqual({
    method: 'PATCH', url: '/api/v1/tenants/t1/migration-tests/c2',
    body: { name: 'Empty name', origin: 'GENERATED', active: true, version: 0, inputs: { customer: '' }, expected: { status: 'SUCCEEDED', outputs: { net: 12.5 }, contains: {}, error: '', maxSeconds: null } },
  })
})

it('agrees only to chosen tests, and offers no production environment', async () => {
  const agree = await screen.findByRole('button', { name: 'Agree to the results of 0' })
  expect(agree.hasAttribute('disabled')).toBe(true)
  fireEvent.click(screen.getByLabelText('Choose Large'))
  fireEvent.click(screen.getByRole('button', { name: 'Agree to the results of 1' }))
  await waitFor(() => expect(sent).toHaveLength(1))
  expect(sent[0]).toMatchObject({ method: 'PUT', body: { caseIds: ['c1'], agreed: true } })
  fireEvent.click(screen.getByPlaceholderText('Environment'))
  expect(await screen.findByText('Test', { selector: '[role=option] *' })).toBeTruthy()
  expect(screen.queryByText('Live')).toBeNull()
})

it('names the columns for recorded runs', () => {
  expect(recordingTemplate({ 'a,b': 'STRING' }, { net: 'NUMBER' })).toBe('name,"in.a,b",out.net,status,error\n')
})
