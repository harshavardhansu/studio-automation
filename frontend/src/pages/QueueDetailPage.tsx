import { Alert, Anchor, Breadcrumbs, Button, Card, Code, Drawer, Group, Menu, Modal, MultiSelect, Pagination, SimpleGrid, Stack, Table, Text, Timeline } from '@mantine/core'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { Link, useParams } from 'react-router'
import { useApi } from '../api/client'
import { tenantApi, useAccess, useTenantId } from '../api/hooks'
import type { Page, WorkItem, WorkItemEvent, WorkItemStatus, WorkQueue } from '../api/types'
import { EmptyState, PageHeader, QueryState, StatusBadge, WideTable } from '../components/common'
import { formatDateTime, useActionMutation } from '../components/helpers'
import { useVersions } from '../components/inputs'
import { AddItemForm, QueueForm, type QueueFormValues } from '../components/QueueForms'

const ITEM_STATUSES: WorkItemStatus[] = ['NEW', 'IN_PROGRESS', 'RETRY_PENDING', 'SUCCEEDED', 'FAILED', 'DEAD_LETTER', 'CANCELLED']

function ItemDrawer({ tenantId, itemId, canManage, onClose }: { tenantId: string; itemId: string | null; canManage: boolean; onClose: () => void }) {
  const api = useApi()
  const detail = useQuery({
    queryKey: ['tenant', tenantId, 'queues', 'item', itemId],
    queryFn: () => api.get<{ item: WorkItem; events: WorkItemEvent[] }>(tenantApi(tenantId, `/work-items/${itemId}`)),
    enabled: !!itemId,
    refetchInterval: 3000,
  })
  const invalidate = [['tenant', tenantId, 'queues']]
  const requeue = useActionMutation({
    action: () => api.post<WorkItem>(tenantApi(tenantId, `/work-items/${itemId}/requeue`)),
    invalidate,
    successMessage: 'Item requeued',
  })
  const cancel = useActionMutation({
    action: () => api.post<WorkItem>(tenantApi(tenantId, `/work-items/${itemId}/cancel`)),
    invalidate,
    successMessage: 'Item cancelled',
  })
  return (
    <Drawer opened={!!itemId} onClose={onClose} position="right" size="lg" title="Work item">
      <QueryState query={detail}>
        {({ item, events }) => (
          <Stack>
            <Group>
              <StatusBadge value={item.status} />
              <Text size="sm">{item.reference ?? 'No reference'}</Text>
              <Text size="sm" c="dimmed">
                attempts {item.attempts}
              </Text>
            </Group>
            {item.nextAttemptAt && <Text size="sm">Next attempt {formatDateTime(item.nextAttemptAt)}</Text>}
            {item.executionId && (
              <Anchor component={Link} to={`/t/${tenantId}/executions/${item.executionId}`} size="sm">
                Latest execution {item.executionId.slice(-12)}
              </Anchor>
            )}
            <Text fw={500} size="sm">
              Payload
            </Text>
            <Code block>{JSON.stringify(item.payload, null, 2)}</Code>
            {item.result !== null && item.result !== undefined && (
              <>
                <Text fw={500} size="sm">
                  Result
                </Text>
                <Code block>{JSON.stringify(item.result, null, 2)}</Code>
              </>
            )}
            {item.lastError && (
              <Text size="sm" c="red">
                {item.lastError.code}: {item.lastError.message}
              </Text>
            )}
            {canManage && (
              <Group>
                {['FAILED', 'DEAD_LETTER', 'CANCELLED'].includes(item.status) && (
                  <Button size="xs" onClick={() => requeue.mutate(undefined)} loading={requeue.isPending}>
                    Requeue
                  </Button>
                )}
                {['NEW', 'RETRY_PENDING', 'IN_PROGRESS'].includes(item.status) && (
                  <Button size="xs" color="red" variant="light" onClick={() => cancel.mutate(undefined)} loading={cancel.isPending}>
                    Cancel item
                  </Button>
                )}
              </Group>
            )}
            <Text fw={500} size="sm" mt="sm">
              History
            </Text>
            <Timeline bulletSize={12}>
              {events.map((e, i) => (
                <Timeline.Item key={i} title={<StatusBadge value={e.toStatus} />}>
                  <Text size="sm">
                    {e.event}
                    {e.detail ? ` · ${e.detail}` : ''}
                  </Text>
                  <Text size="xs" c="dimmed">
                    {formatDateTime(e.occurredAt)} · {e.actor}
                    {e.executionId && (
                      <>
                        {' · '}
                        <Anchor component={Link} to={`/t/${tenantId}/executions/${e.executionId}`} inherit>
                          execution
                        </Anchor>
                      </>
                    )}
                  </Text>
                </Timeline.Item>
              ))}
            </Timeline>
          </Stack>
        )}
      </QueryState>
    </Drawer>
  )
}

export function QueueDetailPage() {
  const tenantId = useTenantId()
  const { queueId = '' } = useParams()
  const api = useApi()
  const { permissions } = useAccess(tenantId)
  const [statuses, setStatuses] = useState<string[]>([])
  const [page, setPage] = useState(0)
  const [adding, setAdding] = useState(false)
  const [editing, setEditing] = useState(false)
  const [openItem, setOpenItem] = useState<string | null>(null)

  const queue = useQuery({
    queryKey: ['tenant', tenantId, 'queues', queueId],
    queryFn: () => api.get<WorkQueue>(tenantApi(tenantId, `/queues/${queueId}`)),
    refetchInterval: 5000,
  })
  const { args } = useVersions(tenantId, queue.data?.automationId ?? null, queue.data?.versionNumber ?? null)
  const argument = args?.find((a) => a.name === queue.data?.itemArgument)
  const query = new URLSearchParams({ page: String(page), size: '50' })
  statuses.forEach((s) => query.append('status', s))
  const items = useQuery({
    queryKey: ['tenant', tenantId, 'queues', queueId, 'items', query.toString()],
    queryFn: () => api.get<Page<WorkItem>>(tenantApi(tenantId, `/queues/${queueId}/items?${query.toString()}`)),
    refetchInterval: 5000,
  })
  const invalidate = [['tenant', tenantId, 'queues']]
  const add = useActionMutation({
    action: (body: { reference: string; payload: unknown; priority: number }) =>
      api.post<WorkItem>(tenantApi(tenantId, `/queues/${queueId}/items`), body),
    invalidate,
    successMessage: 'Item added',
    onSuccess: () => setAdding(false),
  })
  const update = useActionMutation({
    action: ({ values, status }: { values: QueueFormValues; status: WorkQueue['status'] }) =>
      api.patch<WorkQueue>(tenantApi(tenantId, `/queues/${queueId}`), { queue: values, status, version: queue.data?.version }),
    invalidate,
    successMessage: 'Queue saved',
    onSuccess: () => setEditing(false),
  })

  return (
    <QueryState query={queue} page="Work queue">
      {(q) => {
        const canManage = permissions.can('queue:manage', q.workspaceId)
        const values: QueueFormValues = {
          name: q.name,
          description: q.description,
          automationId: q.automationId,
          versionNumber: q.versionNumber,
          environmentId: q.environmentId,
          itemArgument: q.itemArgument,
          maxConcurrency: q.maxConcurrency,
          maxAttempts: q.maxAttempts,
          retryInitialSeconds: q.retryInitialSeconds,
          retryBackoff: q.retryBackoff,
        }
        return (
          <>
            <Breadcrumbs mb="sm">
              <Anchor component={Link} to={`/t/${tenantId}/queues`} size="sm">
                Work queues
              </Anchor>
              <Text size="sm">{q.name}</Text>
            </Breadcrumbs>
            {q.status === 'ACTIVE' && q.blocked && (
              <Alert color="orange" mb="md" title="Items wait">
                {q.blocked}
              </Alert>
            )}
            <PageHeader
              title={q.name}
              description={q.description || undefined}
              actions={
                <>
                  <StatusBadge value={q.status} />
                  {canManage && q.status !== 'ARCHIVED' && <Button onClick={() => setAdding(true)}>Add item</Button>}
                  {canManage && (
                    <Menu position="bottom-end">
                      <Menu.Target>
                        <Button variant="default">Manage</Button>
                      </Menu.Target>
                      <Menu.Dropdown>
                        <Menu.Item onClick={() => setEditing(true)}>Edit settings</Menu.Item>
                        {q.status === 'ACTIVE' && (
                          <Menu.Item onClick={() => update.mutate({ values, status: 'PAUSED' })}>Pause dispatching</Menu.Item>
                        )}
                        {q.status !== 'ACTIVE' && (
                          <Menu.Item onClick={() => update.mutate({ values, status: 'ACTIVE' })}>Activate</Menu.Item>
                        )}
                        {q.status !== 'ARCHIVED' && (
                          <Menu.Item color="red" onClick={() => update.mutate({ values, status: 'ARCHIVED' })}>
                            Archive
                          </Menu.Item>
                        )}
                      </Menu.Dropdown>
                    </Menu>
                  )}
                </>
              }
            />
            <Stack gap="lg">
              <Card withBorder padding="md">
                <SimpleGrid cols={{ base: 2, sm: 4, md: 7 }}>
                  {ITEM_STATUSES.map((s) => (
                    <Stack key={s} gap={2} style={{ cursor: 'pointer' }} onClick={() => setStatuses([s])}>
                      <StatusBadge value={s} />
                      <Text fw={600} size="lg">
                        {q.counts[s]}
                      </Text>
                    </Stack>
                  ))}
                </SimpleGrid>
                <Text size="xs" c="dimmed" mt="sm">
                  Runs {q.automationName} v{q.versionNumber} with the payload as <Code>{q.itemArgument}</Code> · at most {q.maxConcurrency}{' '}
                  at a time · {q.maxAttempts} attempts, first retry after {q.retryInitialSeconds} s, backoff ×{q.retryBackoff}
                </Text>
              </Card>
              <Group>
                <MultiSelect
                  placeholder={statuses.length ? undefined : 'All statuses'}
                  data={ITEM_STATUSES.map((s) => ({ value: s, label: s.replaceAll('_', ' ') }))}
                  value={statuses}
                  onChange={(v) => {
                    setStatuses(v)
                    setPage(0)
                  }}
                  clearable
                  w={360}
                />
              </Group>
              <QueryState query={items}>
                {(p) =>
                  p.items.length === 0 ? (
                    <EmptyState>No items.</EmptyState>
                  ) : (
                    <>
                      <WideTable striped highlightOnHover>
                        <Table.Thead>
                          <Table.Tr>
                            <Table.Th>Reference</Table.Th>
                            <Table.Th>Status</Table.Th>
                            <Table.Th>Attempts</Table.Th>
                            <Table.Th>Priority</Table.Th>
                            <Table.Th>Last error</Table.Th>
                            <Table.Th>Updated</Table.Th>
                          </Table.Tr>
                        </Table.Thead>
                        <Table.Tbody>
                          {p.items.map((i) => (
                            <Table.Tr key={i.id} style={{ cursor: 'pointer' }} onClick={() => setOpenItem(i.id)}>
                              <Table.Td>{i.reference ?? <Text c="dimmed" size="sm">—</Text>}</Table.Td>
                              <Table.Td>
                                <StatusBadge value={i.status} />
                              </Table.Td>
                              <Table.Td>{i.attempts}</Table.Td>
                              <Table.Td>{i.priority}</Table.Td>
                              <Table.Td>
                                <Text size="sm" c="red" lineClamp={1}>
                                  {i.lastError ? `${i.lastError.code}: ${i.lastError.message}` : ''}
                                </Text>
                              </Table.Td>
                              <Table.Td>
                                <Text size="sm">{formatDateTime(i.updatedAt)}</Text>
                              </Table.Td>
                            </Table.Tr>
                          ))}
                        </Table.Tbody>
                      </WideTable>
                      {p.totalItems > p.size && (
                        <Pagination total={Math.ceil(p.totalItems / p.size)} value={page + 1} onChange={(n) => setPage(n - 1)} />
                      )}
                    </>
                  )
                }
              </QueryState>
            </Stack>
            <ItemDrawer tenantId={tenantId} itemId={openItem} canManage={canManage} onClose={() => setOpenItem(null)} />
            <Modal opened={adding} onClose={() => setAdding(false)} title="Add work item" size="lg">
              <AddItemForm argument={argument} submitting={add.isPending} onCancel={() => setAdding(false)} onSubmit={(body) => add.mutate(body)} />
            </Modal>
            <Modal opened={editing} onClose={() => setEditing(false)} title="Queue settings" size="xl">
              <QueueForm
                tenantId={tenantId}
                initial={values}
                submitting={update.isPending}
                onCancel={() => setEditing(false)}
                onSubmit={(v) => update.mutate({ values: v, status: q.status })}
              />
            </Modal>
          </>
        )
      }}
    </QueryState>
  )
}
