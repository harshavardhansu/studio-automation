import { Alert, Text } from '@mantine/core'
import { Navigate } from 'react-router'
import { useMe } from '../api/hooks'
import { QueryState } from '../components/common'

/** Sends people to their first tenant that is not suspended, platform administrators without one to their page, and tells others that they have none. */
export function HomePage() {
  const me = useMe()
  return (
    <QueryState query={me}>
      {(data) =>
        data.tenants.length > 0 ? (
          <Navigate to={`/t/${(data.tenants.find((t) => t.status === 'ACTIVE') ?? data.tenants[0]).id}`} replace />
        ) : data.platformAdmin ? (
          <Navigate to="/platform" replace />
        ) : (
          <Alert title="No tenant access yet" color="blue" maw={560}>
            <Text size="sm">
              You are signed in as {data.email}, but you are not a member of any tenant. Ask a tenant administrator to add you.
            </Text>
          </Alert>
        )
      }
    </QueryState>
  )
}
