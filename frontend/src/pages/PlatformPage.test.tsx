import { MantineProvider } from '@mantine/core'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { HomePage } from './HomePage'
import { PlatformPage } from './PlatformPage'

vi.mock('react-oidc-context', () => ({ useAuth: () => ({ user: { access_token: 'token' }, signinRedirect: vi.fn() }) }))

const sent: { path: string; body: unknown }[] = []

beforeEach(() => {
  sent.length = 0
  vi.stubGlobal('fetch', vi.fn(async (url: string, options?: RequestInit) => {
    const path = url.replace('/api/v1', '')
    if (options?.method === 'POST') sent.push({ path, body: JSON.parse(String(options.body)) })
    return new Response(JSON.stringify(
      path === '/me' ? { id: 'u', email: 'operator@test', platformAdmin: true, tenants: [] }
      : path === '/platform/organizations' ? [{ id: 'o1', name: 'Sunrise', slug: 'sunrise', status: 'ACTIVE', tenantCount: 0, createdAt: '2026-12-29T08:00:00Z' }]
      : options?.method === 'POST' ? { id: 't1', name: 'Müller' } : []))
  }))
  render(
    <MantineProvider>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter initialEntries={['/']}>
          <Routes>
            <Route path="/" element={<HomePage />} />
            <Route path="/platform" element={<PlatformPage />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>
    </MantineProvider>,
  )
})
afterEach(cleanup)

const field = (name: RegExp) => screen.getByLabelText<HTMLInputElement>(name)
const type = (name: RegExp, value: string) => fireEvent.change(field(name), { target: { value } })

it('leads a platform administrator to the tenants, and suggests what can be known', async () => {
  const open = await screen.findByRole<HTMLButtonElement>('button', { name: 'New tenant' })
  await waitFor(() => expect(open.disabled).toBe(false))
  fireEvent.click(open)
  await screen.findByLabelText(/^Tenant name/)
  type(/^Tenant name/, 'Müller & Söhne')
  expect(field(/^Short name/).value).toBe('muller-sohne')
  // A short name that somebody wrote stays.
  type(/^Short name/, 'mueller')
  type(/^Tenant name/, 'Müller & Söhne GmbH')
  type(/^Email of the first/, 'eva@example.com')
  type(/^Name of the first/, 'Eva')
  fireEvent.submit(field(/^Tenant name/).form!)
  await waitFor(() => expect(sent).toHaveLength(1))
  expect(sent[0]).toEqual({ path: '/platform/tenants', body: {
    organizationId: 'o1', name: 'Müller & Söhne GmbH', slug: 'mueller', initialAdminEmail: 'eva@example.com', initialAdminDisplayName: 'Eva' } })
})
