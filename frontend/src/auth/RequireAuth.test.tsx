import { MantineProvider } from '@mantine/core'
import { act, cleanup, render, screen } from '@testing-library/react'
import { createMemoryRouter, RouterProvider } from 'react-router'
import { afterEach, expect, it, vi } from 'vitest'
import { RequireAuth } from './RequireAuth'

const auth = { isAuthenticated: true, isLoading: false, activeNavigator: undefined, error: undefined, signinRedirect: vi.fn() }
vi.mock('react-oidc-context', async (original) => ({ ...(await original<typeof import('react-oidc-context')>()), useAuth: () => auth }))
afterEach(cleanup)

it('shows no page before the way back from the sign-in is complete', async () => {
  const router = createMemoryRouter(
    [
      { path: '/', element: <RequireAuth>Start page</RequireAuth> },
      { path: '/t/1/marketplace', element: <RequireAuth>Marketplace</RequireAuth> },
    ],
    { initialEntries: ['/?code=abc&state=xyz'] },
  )
  render(
    <MantineProvider>
      <RouterProvider router={router} />
    </MantineProvider>,
  )
  expect(screen.queryByText('Start page')).toBeNull()
  await act(() => router.navigate('/t/1/marketplace', { replace: true }))
  expect(screen.getByText('Marketplace')).toBeTruthy()
  expect(auth.signinRedirect).not.toHaveBeenCalled()
})
