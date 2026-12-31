import { ErrorResponse } from 'oidc-client-ts'
import type { AuthContextProps } from 'react-oidc-context'
import { userManager } from './oidcConfig'

let running: Promise<string | null> | null = null
let leaving = false

/** Whether the page is on its way to a new sign-in. Work that was kept needs no question then. */
export const signingIn = () => leaving

/** Leads to the sign-in, and back to this page afterwards. */
export async function signInAgain(auth: Pick<AuthContextProps, 'signinRedirect'>) {
  leaving = true
  await auth.signinRedirect({ state: { returnTo: window.location.pathname + window.location.search } })
  // We are still here: the identity provider could not be reached.
  leaving = false
}

/**
 * A new access token without a new sign-in, or null when the identity provider has ended the session. Fails when it
 * cannot be reached. All who ask at the same time get the answer of one request.
 */
export function renew(): Promise<string | null> {
  running ??= userManager
    .signinSilent()
    .then(
      (user) => user?.access_token ?? null,
      (error: unknown) => {
        if (error instanceof ErrorResponse) return null
        throw error
      },
    )
    .finally(() => {
      running = null
    })
  return running
}
