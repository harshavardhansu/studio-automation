import { MantineProvider } from '@mantine/core'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { createMemoryRouter, RouterProvider } from 'react-router'
import { afterEach, expect, it, vi } from 'vitest'
import { ApiError } from '../api/client'
import { DashboardPage } from '../pages/DashboardPage'
import { HomePage } from '../pages/HomePage'
import { keep } from '../studio/unsaved'
import { AppLayout } from './AppLayout'

const signoutRedirect = vi.hoisted(() => vi.fn())
vi.mock('react-oidc-context', () => ({ useAuth: () => ({ user: { access_token: 'token' }, signinRedirect: vi.fn(), signoutRedirect }) }))
afterEach(cleanup)

const profile = { id: 'u', email: 'eva@test', displayName: 'Eva', platformAdmin: false, tenants: [{ id: 't1', name: 'Purchasing', slug: 'p', status: 'SUSPENDED', organizationName: 'Example' }] }

it.each([
  ['an account without access to the platform', '/', '/me', 'Your account has not been provisioned.'],
  ['a suspended tenant', '/t/t1', '/tenants/t1/me/access', 'This tenant is suspended.'],
  ['a tenant of others', '/t/t2', '/tenants/t2/me/access', 'You are not a member of this tenant, or your access was removed.'],
])('says why %s sees nothing, and does not ask again and again', async (_, address, refused, reason) => {
  const asked: string[] = []
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    const path = String(url).replace('/api/v1', '')
    asked.push(path)
    if (path === '/me' && refused !== '/me') return new Response(JSON.stringify(profile))
    return new Response(JSON.stringify({ detail: reason }), { status: 403 })
  }))
  show(address)
  expect(await screen.findByText(reason)).toBeTruthy()
  await new Promise((done) => setTimeout(done, 300))
  expect(screen.getByText(reason)).toBeTruthy()
  expect(asked.filter((path) => path === refused)).toHaveLength(1)
  expect(screen.getByRole('heading', { level: 1 })).toBeTruthy()
})

function show(address: string) {
  // As in main.tsx: a refusal is not tried again.
  const client = new QueryClient({ defaultOptions: { queries: { retry: (n, error) => !(error instanceof ApiError && error.status < 500) && n < 2 } } })
  const router = createMemoryRouter([{ element: <AppLayout />, children: [{ path: '/', element: <HomePage /> }, { path: '/t/:tenantId', element: <DashboardPage /> }] }], { initialEntries: [address] })
  render(
    <MantineProvider>
      <QueryClientProvider client={client}>
        <RouterProvider router={router} />
      </QueryClientProvider>
    </MantineProvider>,
  )
}

it('leaves no unsaved work behind at a sign-out', async () => {
  vi.stubGlobal('fetch', vi.fn(async (url: string) => new Response(JSON.stringify(String(url).endsWith('/me') ? { ...profile, tenants: [] } : []))))
  keep('u', 'a1', { definition: { schemaVersion: '1.0', nodes: [] }, draftVersion: 1, entry: 'e' })
  show('/')
  fireEvent.click(screen.getByRole('button', { name: 'Account' }))
  fireEvent.click(await screen.findByRole('menuitem', { name: 'Sign out' }))
  expect(sessionStorage).toHaveLength(0)
  expect(signoutRedirect).toHaveBeenCalledTimes(1)
})
