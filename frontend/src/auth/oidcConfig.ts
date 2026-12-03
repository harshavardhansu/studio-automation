import type { AuthProviderProps } from 'react-oidc-context'
import { WebStorageStateStore } from 'oidc-client-ts'

/**
 * OpenID Connect settings. Authorization Code flow with PKCE against the configured identity
 * provider (Keycloak locally). Tokens are kept in sessionStorage, so they do not survive closing
 * the browser tab, and are refreshed silently before they expire.
 */
export const oidcConfig: AuthProviderProps = {
  authority: import.meta.env.VITE_OIDC_AUTHORITY ?? 'http://localhost:8180/realms/studio-automation',
  client_id: import.meta.env.VITE_OIDC_CLIENT_ID ?? 'studio-web',
  redirect_uri: `${window.location.origin}/`,
  post_logout_redirect_uri: `${window.location.origin}/`,
  scope: 'openid profile email',
  automaticSilentRenew: true,
  userStore: new WebStorageStateStore({ store: window.sessionStorage }),
}

export type SignInState = { returnTo?: string }
