import { Alert, Button, Code, Group, Stack } from '@mantine/core'
import { isRouteErrorResponse, useRouteError } from 'react-router'

/** Shown in place of a page that failed to render, inside the normal layout so navigation keeps working. */
export function RouteError() {
  const error = useRouteError()
  const message = isRouteErrorResponse(error)
    ? `${error.status} ${error.statusText}`
    : error instanceof Error
      ? error.message
      : 'Unknown error'
  return (
    <Stack maw={720}>
      <Alert color="red" title="This page failed to load">
        <Stack gap="xs">
          <span>Something went wrong while showing this page. Your saved work is not affected.</span>
          <Code block>{message}</Code>
        </Stack>
      </Alert>
      <Group>
        <Button variant="default" onClick={() => window.location.reload()}>
          Reload page
        </Button>
      </Group>
    </Stack>
  )
}
