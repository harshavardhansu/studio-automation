import { MantineProvider } from '@mantine/core'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { TriggersPanel } from './TriggersPanel'

vi.mock('react-oidc-context', () => ({ useAuth: () => ({ user: { access_token: 'token' }, signinRedirect: vi.fn() }) }))
// Hundreds of them make this test slow.
vi.hoisted(() => {
  Intl.supportedValuesOf = () => ['Asia/Kolkata', 'Europe/Berlin', 'Pacific/Auckland']
})

const args = [
  { name: 'customer', direction: 'IN', type: 'STRING', required: true },
  { name: 'result', direction: 'IN', type: 'OBJECT', required: true },
]
const nightly = {
  id: 't7', name: 'Nightly', automationId: 'a1', versionNumber: 1, environmentId: null, kind: 'SCHEDULE', enabled: true, inputs: { customer: 'Priya', result: { a: 1 } },
  scheduleType: 'CRON', runAt: null, cron: '0 0 9 * * 1-5', timeZone: 'Europe/Berlin', startAt: '2027-01-01T00:00:00Z', endAt: null, excludedDates: ['2027-01-06'],
  misfirePolicy: 'RUN_ONCE', nextFireAt: null, sourceAutomationId: null, sourceStatuses: [], upstreamArgument: null, version: 3, problem: null,
}
const sent: { method: string; path: string; body: Record<string, unknown> }[] = []

beforeEach(async () => {
  sent.length = 0
  vi.stubGlobal('fetch', vi.fn(async (url: string, options?: RequestInit) => {
    const [path] = url.split('/tenants/t1')[1].split('?')
    if (options?.method && options.method !== 'GET' && !path.endsWith('cron-preview')) sent.push({ method: options.method, path, body: JSON.parse(String(options.body)) })
    const answer = path === '/triggers' && options?.method !== 'POST' ? [nightly] : path.startsWith('/triggers') ? (path.endsWith('cron-preview') ? ['2027-01-06T09:00:00+01:00', '2027-01-07T09:00:00+01:00'] : nightly)
      : path.endsWith('/versions') ? [{ id: 'v1', versionNumber: 1, status: 'PUBLISHED', definitionHash: 'h' }, { id: 'v2', versionNumber: 2, status: 'PUBLISHED', definitionHash: 'i' }]
        : path.includes('/versions/') ? { definition: { arguments: args } } : path === '/automations' ? { items: [{ id: 'a2', name: 'Import' }] } : []
    return new Response(JSON.stringify(answer))
  }))
  render(
    <MantineProvider>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter>
          <TriggersPanel tenantId="t1" automationId="a1" canManage />
        </MemoryRouter>
      </QueryClientProvider>
    </MantineProvider>,
  )
  await screen.findByText('Monday to Friday at 09:00 (Europe/Berlin)')
})
afterEach(cleanup)

const press = (name: string) => fireEvent.click(screen.getByRole('button', { name }))
const type = async (name: RegExp, value: string) => fireEvent.change(await screen.findByLabelText(name), { target: { value } })
const choose = async (list: RegExp, option: string) => {
  const box = screen.getByRole('combobox', { name: list })
  // The list opens only once its entries have arrived.
  await waitFor(() => {
    if (box.getAttribute('aria-expanded') !== 'true') fireEvent.click(box)
    expect(screen.getByRole('option', { name: option, hidden: true })).toBeTruthy()
  })
  fireEvent.click(screen.getByRole('option', { name: option, hidden: true }))
}
const add = async () => {
  press('Add trigger')
  await type(/^Name/, 'Weekly')
  // The newest version is chosen already, so its inputs are asked for.
  await type(/^customer/, 'Ben')
}

it('is told in words when a schedule runs', async () => {
  await add()
  await type(/^result/, '{"b": 2}')
  await choose(/^How often/, 'Every week')
  await choose(/^On$/, 'Friday')
  await type(/^At/, '14:30')
  await type(/^Not on these days/, '2027-04-02')
  press('Add day')
  press('Create trigger')
  await waitFor(() => expect(sent).toHaveLength(1))
  expect(sent[0]).toMatchObject({ method: 'POST', path: '/triggers' })
  expect(sent[0].body).toMatchObject({
    name: 'Weekly', kind: 'SCHEDULE', scheduleType: 'CRON', cron: '30 14 * * 5', excludedDates: ['2027-04-02'], versionNumber: 2, inputs: { customer: 'Ben', result: { b: 2 } },
  })
})

it('does not save a schedule while an input is missing', async () => {
  await add()
  press('Create trigger')
  expect(await screen.findAllByText('Please fill this in.')).toHaveLength(1)
  expect(sent).toHaveLength(0)
})

it('runs once at a time on the own clock, whatever time zone was chosen before', async () => {
  await add()
  await type(/^result/, '{}')
  await choose(/^Time zone/, 'Pacific/Auckland')
  fireEvent.click(screen.getByRole('radio', { name: 'Once' }))
  expect(screen.getByRole('button', { name: 'Create trigger' }).hasAttribute('disabled')).toBe(true)
  await type(/^Run at/, '2027-02-03T10:00')
  press('Create trigger')
  await waitFor(() => expect(sent).toHaveLength(1))
  expect(sent[0].body).toMatchObject({ scheduleType: 'ONCE', cron: null, runAt: new Date('2027-02-03T10:00').toISOString(), timeZone: Intl.DateTimeFormat().resolvedOptions().timeZone })
})

it('does not ask for the input that takes the result of another automation', async () => {
  await add()
  fireEvent.click(screen.getByRole('radio', { name: 'After another automation' }))
  await choose(/^When this automation ends/, 'Import')
  await choose(/^Pass its result to the input/, 'result')
  await waitFor(() => expect(screen.queryByLabelText(/^result/)).toBeNull())
  press('Create trigger')
  await waitFor(() => expect(sent).toHaveLength(1))
  expect(sent[0].body).toMatchObject({ kind: 'COMPLETION', sourceAutomationId: 'a2', upstreamArgument: 'result' })
  expect(sent[0].body.inputs).toEqual({ customer: 'Ben' })
})

it('changes a schedule and keeps everything else', async () => {
  press('Change Nightly')
  expect((await screen.findByLabelText<HTMLInputElement>(/^customer/)).value).toBe('Priya')
  await type(/^At/, '10:30')
  press('Save')
  await waitFor(() => expect(sent).toHaveLength(1))
  expect(sent[0]).toMatchObject({ method: 'PUT', path: '/triggers/t7' })
  expect(sent[0].body.version).toBe(3)
  expect(sent[0].body.trigger).toMatchObject({
    name: 'Nightly', versionNumber: 1, cron: '30 10 * * 1-5', timeZone: 'Europe/Berlin', startAt: nightly.startAt, excludedDates: ['2027-01-06'], misfirePolicy: 'RUN_ONCE', inputs: nightly.inputs,
  })
})

it('does not announce a run on a day that is left out', async () => {
  press('Change Nightly')
  const line = await screen.findByText(/^Next( .*)?: /)
  expect(line.textContent).toContain(new Date('2027-01-07T09:00:00+01:00').toLocaleString())
  expect(line.textContent).not.toContain(new Date('2027-01-06T09:00:00+01:00').toLocaleString())
})
