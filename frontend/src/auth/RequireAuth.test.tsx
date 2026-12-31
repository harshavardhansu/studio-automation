import { MantineProvider } from '@mantine/core'
import { act, cleanup, render, screen } from '@testing-library/react'
import { ErrorResponse } from 'oidc-client-ts'
import { createMemoryRouter, MemoryRouter, RouterProvider } from 'react-router'
import { afterEach, expect, it, vi } from 'vitest'
import { userManager } from './oidcConfig'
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

it('keeps the page while the sign-in cannot be renewed, and tries again', async () => {
  vi.useFakeTimers()
  const again = vi.spyOn(userManager, 'signinSilent').mockRejectedValue(new TypeError('Failed to fetch'))
  const show = () => (
    <MantineProvider>
      <MemoryRouter>
        <RequireAuth>Unsaved work</RequireAuth>
      </MemoryRouter>
    </MantineProvider>
  )
  Object.assign(auth, { error: { source: 'renewSilent', message: 'Failed to fetch' } })
  const { rerender } = render(show())
  expect(screen.getByText('Unsaved work')).toBeTruthy()
  await act(() => vi.advanceTimersByTimeAsync(11_000))
  expect(again).toHaveBeenCalledTimes(2)
  // It worked: the library reports the new user, and the error is gone.
  Object.assign(auth, { error: undefined })
  rerender(show())
  await act(() => vi.advanceTimersByTimeAsync(11_000))
  expect(again).toHaveBeenCalledTimes(2)
  // The session has ended: there is nothing to try again.
  again.mockReset().mockRejectedValue(new ErrorResponse({ error: 'invalid_grant' }))
  Object.assign(auth, { error: { source: 'renewSilent', message: 'Session not active' } })
  rerender(show())
  await act(() => vi.advanceTimersByTimeAsync(16_000))
  expect(again).toHaveBeenCalledTimes(1)
  // Another failure of the sign-in is shown.
  Object.assign(auth, { error: { source: 'signinCallback', message: 'State not found' } })
  rerender(show())
  expect(screen.getByText('State not found')).toBeTruthy()
  Object.assign(auth, { error: undefined })
  vi.useRealTimers()
})

it('comes back to the same page after another try', () => {
  window.history.pushState(null, '', '/t/t1/queues')
  Object.assign(auth, { error: { source: 'signinRedirect', message: 'Failed to fetch' } })
  auth.signinRedirect.mockClear()
  render(
    <MantineProvider>
      <MemoryRouter>
        <RequireAuth>Page</RequireAuth>
      </MemoryRouter>
    </MantineProvider>,
  )
  screen.getByRole('button', { name: 'Try again' }).click()
  expect(auth.signinRedirect).toHaveBeenCalledWith({ state: { returnTo: '/t/t1/queues' } })
  Object.assign(auth, { error: undefined })
  window.history.pushState(null, '', '/')
})
