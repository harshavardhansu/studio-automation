import { MantineProvider } from '@mantine/core'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { Execution } from '../api/types'
import { RunExecutionModal } from './RunExecutionModal'

vi.mock('react-oidc-context', () => ({ useAuth: () => ({ user: { access_token: 'token' }, signinRedirect: vi.fn() }) }))

const version = { id: 'v2', versionNumber: 2, status: 'PUBLISHED', definitionHash: 'h', changeNotes: '' }
const args = [
  { name: 'customer', direction: 'IN', type: 'STRING', required: true, description: 'Who gets the greeting' },
  { name: 'amount', direction: 'IN', type: 'NUMBER', required: false },
  { name: 'country', direction: 'IN', type: 'STRING', required: true, defaultValue: 'IN' },
  { name: 'greeting', direction: 'OUT', type: 'STRING', required: true },
]
const sent: { body: Record<string, unknown>; key: string | null }[] = []

const show = (like?: Partial<Execution>) =>
  render(
    <MantineProvider>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter>
          <RunExecutionModal tenantId="t1" automationId="a1" automationName="Welcome" opened onClose={() => {}} like={like as Execution | undefined} />
        </MemoryRouter>
      </QueryClientProvider>
    </MantineProvider>,
  )

beforeEach(() => {
  sent.length = 0
  vi.stubGlobal('fetch', vi.fn(async (url: string, options?: RequestInit) => {
    if (options?.method === 'POST') sent.push({ body: JSON.parse(String(options.body)), key: new Headers(options.headers).get('Idempotency-Key') })
    const answer = options?.method === 'POST' ? { id: 'e1', status: 'QUEUED' } : url.endsWith('/versions') ? [{ ...version, id: 'v1', versionNumber: 1 }, version]
      : url.includes('/versions/') ? { ...version, definition: { arguments: args } } : url.endsWith('/execution-policy') ? { environmentRequired: false } : []
    return new Response(JSON.stringify(answer))
  }))
  show()
})
afterEach(cleanup)

const field = (name: RegExp) => screen.findByRole<HTMLInputElement>('textbox', { name })
const type = (box: HTMLElement, value: string) => fireEvent.change(box, { target: { value } })
const run = () => fireEvent.click(screen.getByRole('button', { name: 'Run' }))

it('starts the newest version with what was filled in', async () => {
  type(await field(/^customer/), 'Priya & Söhne')
  type(await field(/^amount/), ' 1234.50 ')
  run()
  await waitFor(() => expect(sent).toHaveLength(1))
  // The country was left empty: the workflow takes its own default.
  expect(sent[0].body).toMatchObject({ automationId: 'a1', versionNumber: 2 })
  expect(sent[0].body.inputs).toEqual({ customer: 'Priya & Söhne', amount: 1234.5 })
  expect(sent[0].key).toBeTruthy()
  expect(screen.queryByText('greeting')).toBeNull()
})

it('does not start while something needed is missing', async () => {
  await field(/^customer/)
  expect(screen.getByText('If left empty: IN')).toBeTruthy()
  expect(screen.queryByText('Please fill this in.')).toBeNull()
  run()
  expect(await screen.findAllByText('Please fill this in.')).toHaveLength(1)
  type(await field(/^customer/), 'Priya')
  expect(screen.queryByText('Please fill this in.')).toBeNull()
  expect(sent).toHaveLength(0)
})

it('does not start with a wrong number', async () => {
  type(await field(/^customer/), 'Priya')
  type(await field(/^amount/), '1.234,50')
  expect(await screen.findByText('Enter a number, with a point for the decimals: 1234.50')).toBeTruthy()
  expect(screen.getByRole('button', { name: 'Run' }).hasAttribute('disabled')).toBe(true)
})

it('takes the inputs as JSON, too', async () => {
  type(await field(/^customer/), 'Priya')
  fireEvent.click(screen.getByRole('button', { name: 'Write as JSON' }))
  const box = await field(/^Inputs as JSON/)
  expect(JSON.parse(box.value)).toEqual({ customer: 'Priya' })
  for (const [text, reason] of [['{"customer": ', 'Inputs are not valid JSON.'], ['[1, 2]', 'Inputs must be a JSON object.']]) {
    type(box, text)
    expect(await screen.findByText(reason)).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Run' }).hasAttribute('disabled')).toBe(true)
  }
  const typed = '{"customer": "Ben", "amount": 5}'
  type(box, typed)
  // Leaving the field must not rewrite the text: the window would grow, and the click on "Run" would miss.
  fireEvent.blur(box)
  expect(box.value).toBe(typed)
  fireEvent.click(screen.getByRole('button', { name: 'Back to the fields' }))
  expect((await field(/^customer/)).value).toBe('Ben')
  expect((await field(/^amount/)).value).toBe('5')
  run()
  await waitFor(() => expect(sent).toHaveLength(1))
  expect(sent[0].body.inputs).toEqual({ customer: 'Ben', amount: 5 })
})

it('starts from an earlier execution, so that one input can be corrected', async () => {
  cleanup()
  show({ versionNumber: 1, environmentId: 'e1', priority: 70, inputs: { customer: 'Priya', amount: 5 } })
  expect((await field(/^customer/)).value).toBe('Priya')
  type(await field(/^amount/), '6')
  run()
  await waitFor(() => expect(sent).toHaveLength(1))
  expect(sent[0].body).toEqual({ automationId: 'a1', versionNumber: 1, environmentId: 'e1', priority: 70, inputs: { customer: 'Priya', amount: 6 } })
})
