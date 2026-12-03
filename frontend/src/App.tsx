import { AppShell, Badge, Container, Group, Text, Title } from '@mantine/core'
import { useQuery } from '@tanstack/react-query'
import { fetchBackendStatus, type BackendStatus } from './api/health'

const statusColor: Record<BackendStatus, string> = {
  UP: 'green',
  DOWN: 'red',
  UNREACHABLE: 'gray',
}

export function App() {
  const health = useQuery({
    queryKey: ['backend-status'],
    queryFn: ({ signal }) => fetchBackendStatus(signal),
    refetchInterval: 15_000,
  })

  return (
    <AppShell header={{ height: 56 }} padding="md">
      <AppShell.Header>
        <Group h="100%" px="md" justify="space-between">
          <Title order={4}>STUDIO AUTOMATION</Title>
          <Group gap="xs">
            <Text size="sm" c="dimmed">
              Backend
            </Text>
            <Badge color={health.data ? statusColor[health.data] : 'gray'} variant="light">
              {health.data ?? 'CHECKING'}
            </Badge>
          </Group>
        </Group>
      </AppShell.Header>
      <AppShell.Main>
        <Container size="md" py="xl">
          <Title order={2}>Control Center</Title>
          <Text c="dimmed" mt="sm">
            Platform foundation is in place. Sign-in and Control Center features are being built in Phase 1.
          </Text>
        </Container>
      </AppShell.Main>
    </AppShell>
  )
}
