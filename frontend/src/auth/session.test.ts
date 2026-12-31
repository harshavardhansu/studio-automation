import { ErrorResponse } from 'oidc-client-ts'
import { beforeEach, expect, it, vi } from 'vitest'
import { userManager } from './oidcConfig'
import { renew, signInAgain, signingIn } from './session'

const silent = vi.spyOn(userManager, 'signinSilent')
beforeEach(() => void silent.mockReset())

it('renews once for all who ask at the same time', async () => {
  silent.mockResolvedValue({ access_token: 'fresh' } as never)
  expect(await Promise.all([renew(), renew(), renew()])).toEqual(['fresh', 'fresh', 'fresh'])
  expect(silent).toHaveBeenCalledTimes(1)
  await renew()
  expect(silent).toHaveBeenCalledTimes(2)
})

it('tells an ended session from a missing connection', async () => {
  silent.mockRejectedValueOnce(new ErrorResponse({ error: 'invalid_grant' }))
  expect(await renew()).toBeNull()
  silent.mockRejectedValueOnce(new TypeError('Failed to fetch'))
  await expect(renew()).rejects.toThrow('Failed to fetch')
})

it('leads to the sign-in and back to the same page, and says so meanwhile', async () => {
  window.history.pushState(null, '', '/t/t1/automations/a1/studio?activity=log1')
  let failed = () => {}
  const signinRedirect = vi.fn(() => new Promise<void>((resolve) => (failed = resolve)))
  const way = signInAgain({ signinRedirect })
  expect(signinRedirect).toHaveBeenCalledWith({ state: { returnTo: '/t/t1/automations/a1/studio?activity=log1' } })
  expect(signingIn()).toBe(true)
  // The page is still there, because the identity provider could not be reached.
  failed()
  await way
  expect(signingIn()).toBe(false)
  window.history.pushState(null, '', '/')
})
