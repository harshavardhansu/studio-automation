import type { AuthProviderProps } from 'react-oidc-context'
import { WebStorageStateStore } from 'oidc-client-ts'

/** Settings of the installation, served by the gateway as /config.js: one build runs everywhere. */
const installation = (window as { studioConfig?: { authority?: string; clientId?: string } }).studioConfig ?? {}

/**
 * OpenID Connect settings. Authorization Code flow with PKCE against the configured identity
 * provider (Keycloak locally). Tokens are kept in sessionStorage, so they do not survive closing
 * the browser tab, and are refreshed silently before they expire.
 */
export const oidcConfig: AuthProviderProps = {
  authority: installation.authority ?? import.meta.env.VITE_OIDC_AUTHORITY ?? 'http://localhost:8180/realms/studio-automation',
  client_id: installation.clientId ?? import.meta.env.VITE_OIDC_CLIENT_ID ?? 'studio-web',
  redirect_uri: `${window.location.origin}/`,
  post_logout_redirect_uri: `${window.location.origin}/`,
  scope: 'openid profile email',
  automaticSilentRenew: true,
  userStore: new WebStorageStateStore({ store: window.sessionStorage }),
}

export type SignInState = { returnTo?: string }
