import { MantineProvider } from '@mantine/core'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useParams } from 'react-router'
import { afterEach, expect, it, vi } from 'vitest'
import { HomePage } from './HomePage'

vi.mock('react-oidc-context', () => ({ useAuth: () => ({ user: { access_token: 'token' }, signinRedirect: vi.fn() }) }))
afterEach(cleanup)

const Tenant = () => <p>Tenant {useParams().tenantId}</p>
const tenant = (id: string, status: string) => ({ id, name: id, slug: id, status, organizationName: 'Example' })

it.each([
  ['to the first tenant that is not suspended', [tenant('a', 'SUSPENDED'), tenant('b', 'ACTIVE')], 'Tenant b'],
  ['to the only one, although it is suspended', [tenant('a', 'SUSPENDED')], 'Tenant a'],
  ['nowhere without a tenant', [], 'No tenant access yet'],
])('leads people %s', async (_, tenants, seen) => {
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({ id: 'u', email: 'eva@test', platformAdmin: false, tenants }))))
  render(
    <MantineProvider>
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter>
          <Routes>
            <Route path="/" element={<HomePage />} />
            <Route path="/t/:tenantId" element={<Tenant />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>
    </MantineProvider>,
  )
  expect(await screen.findByText(seen)).toBeTruthy()
})
