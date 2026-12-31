import { Alert, Card, SimpleGrid, Stack, Table, Text, Title } from '@mantine/core'
import { useQuery } from '@tanstack/react-query'
import { useApi } from '../api/client'
import type { SystemStatus as Status } from '../api/operations'
import { EmptyState, QueryState, StatusBadge, WideTable } from './common'
import { formatDateTime, many } from './helpers'

function Fact({ label, value, note }: { label: string; value: string; note?: string }) {
  return (
    <Card withBorder padding="md">
      <Text size="xs" c="dimmed">
        {label}
      </Text>
      <Text fw={600}>{value}</Text>
      {note && (
        <Text size="xs" c="dimmed">
          {note}
        </Text>
      )}
    </Card>
  )
}

/** The state of the platform itself: engine, database, secret store. */
export function SystemStatus() {
  const api = useApi()
  const status = useQuery({ queryKey: ['platform', 'status'], queryFn: () => api.get<Status>('/platform/status'), refetchInterval: 10_000 })
  return (
    <QueryState query={status}>
      {(s) => (
        <Stack gap="lg">
          {!s.nodes.some((n) => n.alive) && <Alert color="red">No engine is running, so no execution goes on.</Alert>}
          <SimpleGrid cols={{ base: 2, md: 4 }}>
            <Fact label="Platform" value={s.version} note={`database schema ${s.schemaVersion}`} />
            <Fact label="PostgreSQL" value={s.database.split(' ')[0]} note={`${(s.databaseBytes / 1024 ** 2).toFixed(0)} MB`} />
            <Fact label="Database connections" value={`${s.connections.mainOpen - s.connections.mainIdle} of ${s.connections.mainMost} in use`} note={`${many(s.connections.mainWaiting, 'request')} waiting`} />
            <Fact label="Secret store" value={s.secretStore.replaceAll('_', ' ').toLowerCase()} note={`tracing ${s.tracing ? 'on' : 'off'}`} />
          </SimpleGrid>
          <div>
            <Title order={2} size="h4" mb="xs">
              Engine
            </Title>
            <Text size="sm" mb="sm">
              {s.overdue === 0 ? 'No task is overdue.' : `${many(s.overdue, 'task is', 'tasks are')} overdue, the oldest for ${s.oldestOverdueSeconds} s.`}
            </Text>
            <WideTable striped>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Server</Table.Th>
                  <Table.Th>State</Table.Th>
                  <Table.Th>Started</Table.Th>
                  <Table.Th>Last sign of life</Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {s.nodes.map((n) => (
                  <Table.Tr key={`${n.host}${n.startedAt}`}>
                    <Table.Td>{n.host}</Table.Td>
                    <Table.Td>
                      <StatusBadge value={n.alive ? 'ONLINE' : 'OFFLINE'} />
                    </Table.Td>
                    <Table.Td>{formatDateTime(n.startedAt)}</Table.Td>
                    <Table.Td>{formatDateTime(n.stoppedAt ?? n.heartbeatAt)}</Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </WideTable>
          </div>
          <div>
            <Title order={2} size="h4" mb="xs">
              Tasks that fail
            </Title>
            {s.failing.length === 0 ? (
              <EmptyState>None.</EmptyState>
            ) : (
              <WideTable striped>
                <Table.Tbody>
                  {s.failing.map((f) => (
                    <Table.Tr key={`${f.kind}${f.subjectId}`}>
                      <Table.Td>
                        {f.kind}
                        <Text size="xs" c="dimmed">
                          {f.tenant}, attempt {f.attempts}, next {formatDateTime(f.dueAt)}
                        </Text>
                      </Table.Td>
                      <Table.Td>
                        <Text size="xs" ff="monospace">
                          {f.lastError}
                        </Text>
                      </Table.Td>
                    </Table.Tr>
                  ))}
                </Table.Tbody>
              </WideTable>
            )}
          </div>
        </Stack>
      )}
    </QueryState>
  )
}
