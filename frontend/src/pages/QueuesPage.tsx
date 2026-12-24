import { Anchor, Button, Modal, Table, Text } from '@mantine/core'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { Link } from 'react-router'
import { useApi } from '../api/client'
import { tenantApi, useAccess, useTenantId } from '../api/hooks'
import type { WorkQueue } from '../api/types'
import { emptyQueue, QueueForm, type QueueFormValues } from '../components/QueueForms'
import { EmptyState, PageHeader, QueryState, StatusBadge } from '../components/common'
import { useActionMutation } from '../components/helpers'

export function QueuesPage() {
  const tenantId = useTenantId()
  const api = useApi()
  const { permissions } = useAccess(tenantId)
  const [creating, setCreating] = useState(false)
  const queues = useQuery({
    queryKey: ['tenant', tenantId, 'queues'],
    queryFn: () => api.get<WorkQueue[]>(tenantApi(tenantId, '/queues')),
    refetchInterval: 5000,
  })
  const create = useActionMutation({
    action: (values: QueueFormValues) => api.post<WorkQueue>(tenantApi(tenantId, '/queues'), values),
    invalidate: [['tenant', tenantId, 'queues']],
    successMessage: (q) => `Queue ${q.name} created`,
    onSuccess: () => setCreating(false),
  })
  return (
    <>
      <PageHeader
        title="Work queues"
        description="Items waiting to be processed by an automation, with retries and dead letters."
        actions={permissions.canAnywhere('queue:manage') && <Button onClick={() => setCreating(true)}>New queue</Button>}
      />
      <QueryState query={queues}>
        {(items) =>
          items.length === 0 ? (
            <EmptyState>No queues yet.</EmptyState>
          ) : (
            <Table.ScrollContainer minWidth={800}>
              <Table striped highlightOnHover>
                <Table.Thead>
                  <Table.Tr>
                    <Table.Th>Queue</Table.Th>
                    <Table.Th>Automation</Table.Th>
                    <Table.Th>Status</Table.Th>
                    <Table.Th>New</Table.Th>
                    <Table.Th>In progress</Table.Th>
                    <Table.Th>Retry pending</Table.Th>
                    <Table.Th>Succeeded</Table.Th>
                    <Table.Th>Failed</Table.Th>
                    <Table.Th>Dead letter</Table.Th>
                  </Table.Tr>
                </Table.Thead>
                <Table.Tbody>
                  {items.map((q) => (
                    <Table.Tr key={q.id}>
                      <Table.Td>
                        <Anchor component={Link} to={`/t/${tenantId}/queues/${q.id}`} size="sm">
                          {q.name}
                        </Anchor>
                      </Table.Td>
                      <Table.Td>
                        <Text size="sm">
                          {q.automationName} v{q.versionNumber}
                        </Text>
                      </Table.Td>
                      <Table.Td>
                        <StatusBadge value={q.status} />
                        {q.status === 'ACTIVE' && q.blocked && (
                          <Text size="xs" c="orange">
                            Items wait: {q.blocked}
                          </Text>
                        )}
                      </Table.Td>
                      <Table.Td>{q.counts.NEW}</Table.Td>
                      <Table.Td>
                        {q.counts.IN_PROGRESS} / {q.maxConcurrency}
                      </Table.Td>
                      <Table.Td>{q.counts.RETRY_PENDING}</Table.Td>
                      <Table.Td>{q.counts.SUCCEEDED}</Table.Td>
                      <Table.Td>{q.counts.FAILED}</Table.Td>
                      <Table.Td>
                        <Text size="sm" c={q.counts.DEAD_LETTER ? 'grape' : undefined} fw={q.counts.DEAD_LETTER ? 600 : undefined}>
                          {q.counts.DEAD_LETTER}
                        </Text>
                      </Table.Td>
                    </Table.Tr>
                  ))}
                </Table.Tbody>
              </Table>
            </Table.ScrollContainer>
          )
        }
      </QueryState>
      <Modal opened={creating} onClose={() => setCreating(false)} title="New work queue" size="xl">
        <QueueForm
          tenantId={tenantId}
          initial={emptyQueue}
          submitting={create.isPending}
          onCancel={() => setCreating(false)}
          onSubmit={(values) => create.mutate(values)}
        />
      </Modal>
    </>
  )
}
