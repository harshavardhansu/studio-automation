import { Alert, Anchor, Text } from '@mantine/core'
import { Link, Navigate } from 'react-router'
import { useMe } from '../api/hooks'
import { QueryState } from '../components/common'

/** Sends the user to their first tenant, or explains that they have none. */
export function HomePage() {
  const me = useMe()
  return (
    <QueryState query={me}>
      {(data) =>
        data.tenants.length > 0 ? (
          <Navigate to={`/t/${data.tenants[0].id}`} replace />
        ) : (
          <Alert title="No tenant access yet" color="blue" maw={560}>
            <Text size="sm">
              You are signed in as {data.email}, but you are not a member of any tenant. Ask a tenant administrator to add you.
            </Text>
            {data.platformAdmin && (
              <Text size="sm" mt="sm">
                As a platform administrator you can create organizations and tenants in{' '}
                <Anchor component={Link} to="/platform">
                  Platform administration
                </Anchor>
                .
              </Text>
            )}
          </Alert>
        )
      }
    </QueryState>
  )
}
