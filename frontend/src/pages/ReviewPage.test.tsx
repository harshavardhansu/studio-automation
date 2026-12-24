import { MantineProvider } from '@mantine/core'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { ReviewPage } from './ReviewPage'

vi.mock('react-oidc-context', () => ({ useAuth: () => ({ user: { access_token: 'token' }, signinRedirect: vi.fn() }) }))

const found = (value: unknown, confidence: number, more = {}) => ({ value, written: String(value ?? ''), page: 1, box: [0.1, 0.1, 0.3, 0.12], confidence, found: 'CAPTION', reasons: [], ...more })
const definition = {
  keywords: [], decimalSeparator: '.', dateOrder: 'DMY', rules: [], aiConnection: '', acceptAt: 0.8,
  fields: [
    { name: 'number', label: 'Invoice number', type: 'STRING', required: true, captions: [], pattern: '', description: '' },
    { name: 'total', label: 'Total', type: 'NUMBER', required: true, captions: [], pattern: '', description: '' },
  ],
  tables: [{ name: 'items', label: 'Items', required: false, until: [], columns: [{ name: 'text', heading: 'Description', type: 'STRING' }] }],
}
const review = {
  review: { id: 'r1', kind: 'REVIEW', title: 'Check Invoice: a.pdf', automationName: 'Invoices', versionNumber: 2, status: 'PENDING' },
  pages: ['p1'],
  document: {
    document: { id: 'd1', name: 'a.pdf' }, kind: definition,
    readings: [{
      number: 1, source: 'MACHINE', problems: [{ code: 'DOUBTFUL', field: 'total', message: 'Total is uncertain (0.60).' }], changes: [],
      data: { definition, reference: { total: 120 }, tables: { items: { rows: [{ text: 'Paper' }], page: 1, confidence: 1, reasons: [] } },
        fields: { number: found('A-7', 1), total: found(119, 0.6, { found: 'AI', reasons: ['Found by the language model m, not by a rule.'] }) } },
    }],
  },
}
const sent: { url: string; body: unknown }[] = []

beforeEach(() => {
  sent.length = 0
  URL.createObjectURL = () => 'blob:page'
  vi.stubGlobal('fetch', vi.fn(async (url: string, options?: RequestInit) => {
    if (options?.method === 'POST') sent.push({ url, body: JSON.parse(String(options.body)) })
    if (url.includes('/pages/')) return new Response('png')
    return new Response(JSON.stringify(options?.method === 'POST' ? { id: 'r1' } : review))
  }))
})
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

function show() {
  render(
    <MantineProvider env="test">
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter initialEntries={['/t/t1/reviews/r1']}>
          <Routes>
            <Route path="/t/:tenantId/reviews/:reviewId" element={<ReviewPage />} />
            <Route path="/t/:tenantId/approvals" element={<p>Inbox</p>} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>
    </MantineProvider>,
  )
}

it('shows what is doubtful, where it stands, and what was expected', async () => {
  show()
  expect(await screen.findByText('Total is uncertain (0.60).')).toBeInTheDocument()
  expect(screen.getByText('60 % · AI')).toBeInTheDocument()
  expect(screen.getByText(/Expected: 120/)).toBeInTheDocument()
  // Choosing a place on the page leads to its value.
  fireEvent.click(await screen.findByLabelText('Show total'))
  expect(screen.getByLabelText('Total')).toHaveFocus()
})

it('sends every value as the reviewer leaves it', async () => {
  show()
  fireEvent.change(await screen.findByLabelText('Total'), { target: { value: '120' } })
  fireEvent.click(screen.getByText('Add row'))
  fireEvent.change(screen.getByLabelText('Description, row 2'), { target: { value: 'Delivery' } })
  fireEvent.change(screen.getByLabelText('Comment'), { target: { value: 'Checked by phone' } })
  fireEvent.click(screen.getByText('Accept values'))
  await waitFor(() => expect(screen.getByText('Inbox')).toBeInTheDocument())
  expect(sent).toEqual([{
    url: '/api/v1/tenants/t1/reviews/r1/decision',
    body: { decision: 'ACCEPTED', fields: { number: 'A-7', total: 120 }, tables: { items: [{ text: 'Paper' }, { text: 'Delivery' }] }, comment: 'Checked by phone' },
  }])
})
