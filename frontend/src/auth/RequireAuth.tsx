import { Alert, Button, Center, Loader, Stack, Text } from '@mantine/core'
import { useEffect, type ReactNode } from 'react'
import { hasAuthParams, useAuth } from 'react-oidc-context'
import { useLocation } from 'react-router'

/** Shows children only to signed-in users; otherwise starts the identity provider's sign-in. */
export function RequireAuth({ children }: { children: ReactNode }) {
  const auth = useAuth()
  // Until the way back to the page before the sign-in is complete. The start page must not be shown in
  // between, because it leads on to the dashboard.
  const { search } = useLocation()
  const returning = hasAuthParams({ search, hash: '' } as Location)
  const shouldRedirect = !hasAuthParams() && !auth.isAuthenticated && !auth.activeNavigator && !auth.isLoading && !auth.error

  useEffect(() => {
    if (shouldRedirect) {
      void auth.signinRedirect({ state: { returnTo: window.location.pathname + window.location.search } })
    }
  }, [shouldRedirect, auth])

  if (auth.error) {
    return (
      <Center h="100vh">
        <Alert color="red" title="Sign-in failed" maw={480}>
          <Stack gap="sm">
            <Text size="sm">{auth.error.message}</Text>
            <Button variant="light" onClick={() => void auth.signinRedirect()}>
              Try again
            </Button>
          </Stack>
        </Alert>
      </Center>
    )
  }
  if (!auth.isAuthenticated || returning) {
    return (
      <Center h="100vh">
        <Stack align="center" gap="xs">
          <Loader size="sm" />
          <Text c="dimmed" size="sm">
            Redirecting to sign-in…
          </Text>
        </Stack>
      </Center>
    )
  }
  return <>{children}</>
}
