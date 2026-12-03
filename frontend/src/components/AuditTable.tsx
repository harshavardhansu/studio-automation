import { Alert, Button, Code, Group, Modal, Pagination, Stack, Table, Text } from '@mantine/core'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { useApi } from '../api/client'
import type { AuditEvent, AuditVerification, Page } from '../api/types'
import { EmptyState, QueryState, StatusBadge } from './common'
import { formatDateTime } from './helpers'

const PAGE_SIZE = 50

/** Paged audit events from {basePath} (tenant or platform), with chain verification. */
export function AuditTable({ basePath, filters, queryKey }: { basePath: string; filters: URLSearchParams; queryKey: unknown[] }) {
  const api = useApi()
  const [page, setPage] = useState(1)
  const [selected, setSelected] = useState<AuditEvent | null>(null)
  const query = new URLSearchParams(filters)
  query.set('page', String(page - 1))
  query.set('size', String(PAGE_SIZE))
  const events = useQuery({
    queryKey: [...queryKey, 'audit', query.toString()],
    queryFn: () => api.get<Page<AuditEvent>>(`${basePath}?${query}`),
  })
  const verification = useQuery({
    queryKey: [...queryKey, 'audit-verification'],
    queryFn: () => api.get<AuditVerification>(`${basePath}/verification`),
    enabled: false,
  })

  return (
    <Stack>
      <Group justify="space-between">
        <Text size="sm" c="dimmed">
          Records are append-only and hash-chained. Verification recomputes every hash in the chain.
        </Text>
        <Button variant="light" size="xs" loading={verification.isFetching} onClick={() => void verification.refetch()}>
          Verify integrity
        </Button>
      </Group>
      {verification.data && (
        <Alert color={verification.data.valid ? 'green' : 'red'} title={verification.data.valid ? 'Chain intact' : 'Chain broken'}>
          {verification.data.valid
            ? `${verification.data.eventsChecked} events checked; every hash matches.`
            : `Problem at sequence ${verification.data.firstInvalidSeq}: ${verification.data.problem}`}
        </Alert>
      )}
      {verification.error && <Alert color="red">Verification failed: {String(verification.error)}</Alert>}
      <QueryState query={events}>
        {(result) =>
          result.items.length === 0 ? (
            <EmptyState>No audit events match.</EmptyState>
          ) : (
            <>
              <Table.ScrollContainer minWidth={800}>
                <Table striped highlightOnHover>
                  <Table.Thead>
                    <Table.Tr>
                      <Table.Th>#</Table.Th>
                      <Table.Th>Time</Table.Th>
                      <Table.Th>Actor</Table.Th>
                      <Table.Th>Action</Table.Th>
                      <Table.Th>Resource</Table.Th>
                      <Table.Th>Outcome</Table.Th>
                    </Table.Tr>
                  </Table.Thead>
                  <Table.Tbody>
                    {result.items.map((e) => (
                      <Table.Tr key={e.id} style={{ cursor: 'pointer' }} onClick={() => setSelected(e)}>
                        <Table.Td>{e.sequence}</Table.Td>
                        <Table.Td>{formatDateTime(e.occurredAt)}</Table.Td>
                        <Table.Td>{e.actorLabel}</Table.Td>
                        <Table.Td>
                          <Code>{e.action}</Code>
                        </Table.Td>
                        <Table.Td>
                          <Text size="sm">{e.resourceType}</Text>
                          {e.resourceId && (
                            <Text size="xs" c="dimmed" ff="monospace">
                              {e.resourceId}
                            </Text>
                          )}
                        </Table.Td>
                        <Table.Td>
                          <StatusBadge value={e.outcome} />
                        </Table.Td>
                      </Table.Tr>
                    ))}
                  </Table.Tbody>
                </Table>
              </Table.ScrollContainer>
              <Group justify="space-between">
                <Text size="sm" c="dimmed">
                  {result.totalItems} events
                </Text>
                {result.totalItems > PAGE_SIZE && (
                  <Pagination total={Math.ceil(result.totalItems / PAGE_SIZE)} value={page} onChange={setPage} />
                )}
              </Group>
            </>
          )
        }
      </QueryState>
      <Modal opened={selected !== null} onClose={() => setSelected(null)} title={`Audit event #${selected?.sequence ?? ''}`} size="lg">
        {selected && (
          <Stack gap="xs">
            <Text size="sm">
              <b>{selected.action}</b> by {selected.actorLabel} at {formatDateTime(selected.occurredAt)}
            </Text>
            <Text size="sm">Client IP: {selected.clientIp ?? '—'}</Text>
            <Text size="sm">
              Resource: {selected.resourceType} {selected.resourceId ?? ''}
            </Text>
            <Code block>{JSON.stringify(selected.details, null, 2)}</Code>
            <Text size="xs" c="dimmed" ff="monospace" style={{ wordBreak: 'break-all' }}>
              hash {selected.hash}
            </Text>
          </Stack>
        )}
      </Modal>
    </Stack>
  )
}
