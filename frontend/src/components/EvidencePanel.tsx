import { Anchor, Card, Code, Group, Image, Loader, SimpleGrid, Stack, Table, Text } from '@mantine/core'
import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router'
import { useApi } from '../api/client'
import { tenantApi } from '../api/hooks'
import type { Evidence, WorkerTask } from '../api/types'
import { EmptyState, QueryState, StatusBadge, WideTable } from './common'
import { formatDateTime } from './helpers'

function EvidenceItem({ tenantId, executionId, evidence }: { tenantId: string; executionId: string; evidence: Evidence }) {
  const api = useApi()
  // Evidence needs the access token, so it is fetched as a blob instead of loaded by URL.
  const content = useQuery({
    queryKey: ['tenant', tenantId, 'evidence', evidence.id],
    queryFn: async () => {
      const blob = await api.blob(tenantApi(tenantId, `/executions/${executionId}/evidence/${evidence.id}/content`))
      return evidence.kind === 'SCREENSHOT' ? URL.createObjectURL(blob) : await blob.text()
    },
    staleTime: Infinity,
  })
  return (
    <Card withBorder padding="sm">
      <Stack gap={6}>
        <Group justify="space-between">
          <Text size="sm" fw={600}>
            {evidence.name}
          </Text>
          <Text size="xs" c="dimmed">
            {(evidence.sizeBytes / 1024).toFixed(1)} KB · {formatDateTime(evidence.createdAt)}
          </Text>
        </Group>
        {content.isPending ? (
          <Loader size="sm" />
        ) : content.isError ? (
          <Text size="sm" c="red">
            Could not load the evidence.
          </Text>
        ) : evidence.kind === 'SCREENSHOT' ? (
          <Anchor href={content.data} target="_blank" rel="noreferrer">
            <Image src={content.data} alt={`Screenshot ${evidence.name}`} radius="sm" />
          </Anchor>
        ) : (
          <Code block tabIndex={0} style={{ maxHeight: 240, overflow: 'auto', whiteSpace: 'pre-wrap' }}>
            {content.data}
          </Code>
        )}
        <Text size="xs" c="dimmed" style={{ wordBreak: 'break-all' }}>
          SHA-256 {evidence.sha256}
        </Text>
      </Stack>
    </Card>
  )
}

/** Worker tasks of an execution and the evidence they left (ADR-0007). */
export function EvidencePanel({ tenantId, executionId }: { tenantId: string; executionId: string }) {
  const api = useApi()
  const tasks = useQuery({
    queryKey: ['tenant', tenantId, 'executions', executionId, 'worker-tasks'],
    queryFn: () => api.get<WorkerTask[]>(tenantApi(tenantId, `/executions/${executionId}/worker-tasks`)),
    refetchInterval: 3000,
  })
  const evidence = useQuery({
    queryKey: ['tenant', tenantId, 'executions', executionId, 'evidence'],
    queryFn: () => api.get<Evidence[]>(tenantApi(tenantId, `/executions/${executionId}/evidence`)),
    refetchInterval: 3000,
  })
  return (
    <Stack>
      <QueryState query={tasks}>
        {(items) =>
          items.length === 0 ? (
            <EmptyState>This execution has no worker tasks.</EmptyState>
          ) : (
            <WideTable>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Activity</Table.Th>
                  <Table.Th>Status</Table.Th>
                  <Table.Th>Worker</Table.Th>
                  <Table.Th>Started</Table.Th>
                  <Table.Th>Finished</Table.Th>
                  <Table.Th>Result</Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {items.map((t) => {
                  const result = t.result as { workerName?: string; error?: { code?: string; message?: string } | null } | null
                  return (
                    <Table.Tr key={t.id}>
                      <Table.Td>
                        <Text size="sm">{t.label}</Text>
                      </Table.Td>
                      <Table.Td>
                        <StatusBadge value={t.status} />
                        {t.waitsFor && (
                          <Text size="xs" c="orange">
                            {t.waitsFor}
                          </Text>
                        )}
                      </Table.Td>
                      <Table.Td>
                        {t.workerId ? (
                          <Anchor component={Link} to={`/t/${tenantId}/workers/${t.workerId}`} size="sm">
                            {result?.workerName ?? 'Worker'}
                          </Anchor>
                        ) : (
                          '—'
                        )}
                      </Table.Td>
                      <Table.Td>
                        <Text size="sm">{formatDateTime(t.startedAt)}</Text>
                      </Table.Td>
                      <Table.Td>
                        <Text size="sm">{formatDateTime(t.finishedAt)}</Text>
                      </Table.Td>
                      <Table.Td>
                        <Text size="sm">{result?.error ? `${result.error.code}: ${result.error.message}` : ''}</Text>
                      </Table.Td>
                    </Table.Tr>
                  )
                })}
              </Table.Tbody>
            </WideTable>
          )
        }
      </QueryState>
      <QueryState query={evidence}>
        {(items) =>
          items.length === 0 ? null : (
            <SimpleGrid cols={{ base: 1, md: 2 }}>
              {items.map((e) => (
                <EvidenceItem key={e.id} tenantId={tenantId} executionId={executionId} evidence={e} />
              ))}
            </SimpleGrid>
          )
        }
      </QueryState>
    </Stack>
  )
}
