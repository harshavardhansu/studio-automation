import { Alert, Anchor, Breadcrumbs, Button, Card, Group, Menu, Modal, SimpleGrid, Stack, Table, Text, Textarea, Timeline } from '@mantine/core'
import { useQuery } from '@tanstack/react-query'
import { useState, type ReactNode } from 'react'
import { Link, useParams } from 'react-router'
import { useApi } from '../api/client'
import { tenantApi, useAccess, useTenantId } from '../api/hooks'
import type { CreatedWorker, Worker, WorkerEvent, WorkerTask } from '../api/types'
import { EmptyState, OwnWord, PageHeader, QueryState, StatusBadge, WideTable } from '../components/common'
import { formatDateTime, useActionMutation } from '../components/helpers'
import { RegistrationKeyModal } from './WorkersPage'

function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div>
      <Text size="xs" c="dimmed">
        {label}
      </Text>
      <Text size="sm" component="div">
        {children}
      </Text>
    </div>
  )
}

function useWorkerAction(tenantId: string, workerId: string | undefined, path: string, message: string, body?: unknown) {
  const api = useApi()
  return useActionMutation({
    action: () => api.post<Worker>(tenantApi(tenantId, `/workers/${workerId}/${path}`), body),
    invalidate: [['tenant', tenantId, 'workers']],
    successMessage: message,
  })
}

export function WorkerDetailPage() {
  const tenantId = useTenantId()
  const { workerId } = useParams()
  const api = useApi()
  const { permissions } = useAccess(tenantId)
  const canManage = permissions.can('worker:manage')
  const [quarantining, setQuarantining] = useState(false)
  const [reason, setReason] = useState('')
  const [revoking, setRevoking] = useState(false)
  const [created, setCreated] = useState<CreatedWorker | null>(null)
  const key = ['tenant', tenantId, 'workers']
  const worker = useQuery({
    queryKey: [...key, workerId],
    queryFn: () => api.get<Worker>(tenantApi(tenantId, `/workers/${workerId}`)),
    refetchInterval: 5000,
  })
  const tasks = useQuery({
    queryKey: [...key, workerId, 'tasks'],
    queryFn: () => api.get<WorkerTask[]>(tenantApi(tenantId, `/workers/${workerId}/tasks`)),
    refetchInterval: 5000,
  })
  const events = useQuery({
    queryKey: [...key, workerId, 'events'],
    queryFn: () => api.get<WorkerEvent[]>(tenantApi(tenantId, `/workers/${workerId}/events`)),
    refetchInterval: 5000,
  })
  const maintenanceOn = useWorkerAction(tenantId, workerId, 'maintenance', 'Maintenance started', { enabled: true })
  const maintenanceOff = useWorkerAction(tenantId, workerId, 'maintenance', 'Maintenance ended', { enabled: false })
  const release = useWorkerAction(tenantId, workerId, 'release', 'Released from quarantine')
  const revoke = useActionMutation({
    action: () => api.post<Worker>(tenantApi(tenantId, `/workers/${workerId}/revoke`)),
    invalidate: [key],
    successMessage: 'Worker revoked',
    onSuccess: () => setRevoking(false),
  })
  const quarantine = useActionMutation({
    action: () => api.post<Worker>(tenantApi(tenantId, `/workers/${workerId}/quarantine`), { reason }),
    invalidate: [key],
    successMessage: 'Worker quarantined',
    onSuccess: () => {
      setQuarantining(false)
      setReason('')
    },
  })
  const newKey = useActionMutation({
    action: () => api.post<CreatedWorker>(tenantApi(tenantId, `/workers/${workerId}/registration-key`)),
    invalidate: [key],
    onSuccess: (c) => setCreated(c),
  })

  return (
    <QueryState query={worker} page="Worker">
      {(w) => (
        <>
          <Breadcrumbs mb="xs">
            <Anchor component={Link} to={`/t/${tenantId}/workers`} size="sm">
              Workers
            </Anchor>
            <Text size="sm">{w.name}</Text>
          </Breadcrumbs>
          <PageHeader
            title={w.name}
            description={w.description || undefined}
            actions={
              <Group>
                <StatusBadge value={w.state} />
                {canManage && w.registration !== 'REVOKED' && (
                  <Menu position="bottom-end">
                    <Menu.Target>
                      <Button variant="default">Actions</Button>
                    </Menu.Target>
                    <Menu.Dropdown>
                      {w.maintenance ? (
                        <Menu.Item onClick={() => maintenanceOff.mutate(undefined)}>End maintenance</Menu.Item>
                      ) : (
                        <Menu.Item onClick={() => maintenanceOn.mutate(undefined)}>Start maintenance</Menu.Item>
                      )}
                      {w.quarantined ? (
                        <Menu.Item onClick={() => release.mutate(undefined)}>Release from quarantine</Menu.Item>
                      ) : (
                        <Menu.Item onClick={() => setQuarantining(true)}>Quarantine…</Menu.Item>
                      )}
                      <Menu.Item onClick={() => newKey.mutate(undefined)}>New registration key</Menu.Item>
                      <Menu.Divider />
                      <Menu.Item color="red" onClick={() => setRevoking(true)}>
                        Revoke…
                      </Menu.Item>
                    </Menu.Dropdown>
                  </Menu>
                )}
              </Group>
            }
          />
          {w.quarantined && (
            <Alert color="red" title="Quarantined" mb="md">
              {w.quarantineReason}
            </Alert>
          )}
          <Card withBorder mb="md">
            <SimpleGrid cols={{ base: 2, md: 4 }}>
              <Field label="Pool">{w.pool}</Field>
              <Field label="Capabilities">
                <Group gap={4}>
                  {w.capabilities.length === 0 ? '—' : w.capabilities.map((c) => (
                    <OwnWord key={c} size="sm">
                      {c}
                    </OwnWord>
                  ))}
                </Group>
              </Field>
              <Field label="Session">{w.sessionType ?? '—'}</Field>
              <Field label="Slots">{w.slots}</Field>
              <Field label="Host">{w.hostName ?? '—'}</Field>
              <Field label="Operating system">{w.os ?? '—'}</Field>
              <Field label="Worker program">{w.agentVersion ?? '—'}</Field>
              <Field label="Consecutive infrastructure failures">{w.consecutiveFailures}</Field>
              <Field label="Registered">{formatDateTime(w.registeredAt)}</Field>
              <Field label="Last heartbeat">{formatDateTime(w.heartbeatAt)}</Field>
              <Field label="Created">{formatDateTime(w.createdAt)}</Field>
            </SimpleGrid>
          </Card>
          <SimpleGrid cols={{ base: 1, lg: 2 }}>
            <Card withBorder>
              <Text fw={600} mb="sm">
                Recent tasks
              </Text>
              <QueryState query={tasks}>
                {(items) =>
                  items.length === 0 ? (
                    <EmptyState>No tasks yet.</EmptyState>
                  ) : (
                    <WideTable>
                      <Table.Thead>
                        <Table.Tr>
                          <Table.Th>Activity</Table.Th>
                          <Table.Th>Status</Table.Th>
                          <Table.Th>Assigned</Table.Th>
                        </Table.Tr>
                      </Table.Thead>
                      <Table.Tbody>
                        {items.map((t) => (
                          <Table.Tr key={t.id}>
                            <Table.Td>
                              <Anchor component={Link} to={`/t/${tenantId}/executions/${t.executionId}`} size="sm">
                                {t.label}
                              </Anchor>
                            </Table.Td>
                            <Table.Td>
                              <StatusBadge value={t.status} />
                            </Table.Td>
                            <Table.Td>
                              <Text size="sm">{formatDateTime(t.assignedAt)}</Text>
                            </Table.Td>
                          </Table.Tr>
                        ))}
                      </Table.Tbody>
                    </WideTable>
                  )
                }
              </QueryState>
            </Card>
            <Card withBorder>
              <Text fw={600} mb="sm">
                History
              </Text>
              <QueryState query={events}>
                {(items) => (
                  <Timeline bulletSize={14} lineWidth={2}>
                    {items.map((e) => (
                      <Timeline.Item key={e.id} title={<StatusBadge value={e.event} />}>
                        <Text size="sm">{e.message}</Text>
                        <Text size="xs" c="dimmed">
                          {formatDateTime(e.occurredAt)} · {e.actor}
                        </Text>
                      </Timeline.Item>
                    ))}
                  </Timeline>
                )}
              </QueryState>
            </Card>
          </SimpleGrid>
          <Modal opened={quarantining} onClose={() => setQuarantining(false)} title="Quarantine worker">
            <Stack>
              <Text size="sm">A quarantined worker takes no tasks until it is released.</Text>
              <Textarea label="Reason" value={reason} onChange={(e) => setReason(e.currentTarget.value)} />
              <Group justify="flex-end">
                <Button color="red" loading={quarantine.isPending} onClick={() => quarantine.mutate(undefined)}>
                  Quarantine
                </Button>
              </Group>
            </Stack>
          </Modal>
          <Modal opened={revoking} onClose={() => setRevoking(false)} title="Revoke worker">
            <Stack>
              <Text size="sm">
                The worker's credentials stop working immediately and cannot be restored. Running tasks will end as unknown when their
                lease expires.
              </Text>
              <Group justify="flex-end">
                <Button color="red" loading={revoke.isPending} onClick={() => revoke.mutate(undefined)}>
                  Revoke
                </Button>
              </Group>
            </Stack>
          </Modal>
          <RegistrationKeyModal created={created} onClose={() => setCreated(null)} />
        </>
      )}
    </QueryState>
  )
}
