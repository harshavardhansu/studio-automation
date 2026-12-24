import { Alert, Anchor, Badge, Button, Code, CopyButton, Group, Modal, Stack, Table, Text, TextInput, Textarea } from '@mantine/core'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { Link } from 'react-router'
import { useApi } from '../api/client'
import { tenantApi, useAccess, useTenantId } from '../api/hooks'
import type { CreatedWorker, Worker } from '../api/types'
import { EmptyState, PageHeader, QueryState, StatusBadge } from '../components/common'
import { formatDateTime, useActionMutation } from '../components/helpers'

/** Shows a one-time registration key and how to use it. The key is never shown again. */
export function RegistrationKeyModal({ created, onClose }: { created: CreatedWorker | null; onClose: () => void }) {
  const server = window.location.origin.replace(':5173', ':8080')
  return (
    <Modal opened={!!created} onClose={onClose} title="Registration key" size="lg">
      {created && (
        <Stack>
          <Alert color="yellow" title="Shown only once">
            Copy this key now. It is valid until {formatDateTime(created.registrationKeyExpiresAt)} and can be used once. Only
            its hash is stored.
          </Alert>
          <Group wrap="nowrap" align="flex-start">
            <Code block style={{ flex: 1, wordBreak: 'break-all' }}>
              {created.registrationKey}
            </Code>
            <CopyButton value={created.registrationKey}>
              {({ copied, copy }) => (
                <Button variant="light" onClick={copy}>
                  {copied ? 'Copied' : 'Copy'}
                </Button>
              )}
            </CopyButton>
          </Group>
          <Text size="sm">
            On the worker machine, run the worker program and paste the key when it reads from standard input:
          </Text>
          <Code block>{`studio-worker register --server ${server} --key -\nstudio-worker run`}</Code>
          <Text size="xs" c="dimmed">
            The worker exchanges the key for its own secret, which it keeps encrypted with Windows DPAPI.
          </Text>
        </Stack>
      )}
    </Modal>
  )
}

export function WorkersPage() {
  const tenantId = useTenantId()
  const api = useApi()
  const { permissions } = useAccess(tenantId)
  const canManage = permissions.can('worker:manage')
  const [creating, setCreating] = useState(false)
  const [form, setForm] = useState({ name: '', pool: 'default', description: '' })
  const [created, setCreated] = useState<CreatedWorker | null>(null)
  const workers = useQuery({
    queryKey: ['tenant', tenantId, 'workers'],
    queryFn: () => api.get<Worker[]>(tenantApi(tenantId, '/workers')),
    refetchInterval: 5000,
  })
  const create = useActionMutation({
    action: () => api.post<CreatedWorker>(tenantApi(tenantId, '/workers'), form),
    invalidate: [['tenant', tenantId, 'workers']],
    successMessage: (c) => `Worker ${c.worker.name} created`,
    onSuccess: (c) => {
      setCreating(false)
      setForm({ name: '', pool: 'default', description: '' })
      setCreated(c)
    },
  })
  return (
    <>
      <PageHeader
        title="Workers"
        description="Machines that run browser and desktop steps for executions. Each worker registers with a one-time key."
        actions={canManage && <Button onClick={() => setCreating(true)}>New worker</Button>}
      />
      <QueryState query={workers}>
        {(items) =>
          items.length === 0 ? (
            <EmptyState>No workers yet. Create one and register the worker program with its key.</EmptyState>
          ) : (
            <Table.ScrollContainer minWidth={900}>
              <Table striped highlightOnHover>
                <Table.Thead>
                  <Table.Tr>
                    <Table.Th>Worker</Table.Th>
                    <Table.Th>State</Table.Th>
                    <Table.Th>Pool</Table.Th>
                    <Table.Th>Capabilities</Table.Th>
                    <Table.Th>Session</Table.Th>
                    <Table.Th>Machine</Table.Th>
                    <Table.Th>Version</Table.Th>
                    <Table.Th>Last heartbeat</Table.Th>
                  </Table.Tr>
                </Table.Thead>
                <Table.Tbody>
                  {items.map((w) => (
                    <Table.Tr key={w.id}>
                      <Table.Td>
                        <Anchor component={Link} to={`/t/${tenantId}/workers/${w.id}`} size="sm">
                          {w.name}
                        </Anchor>
                      </Table.Td>
                      <Table.Td>
                        <StatusBadge value={w.state} />
                      </Table.Td>
                      <Table.Td>
                        <Text size="sm">{w.pool}</Text>
                      </Table.Td>
                      <Table.Td>
                        <Group gap={4}>
                          {w.capabilities.map((c) => (
                            <Badge key={c} variant="outline" size="sm">
                              {c}
                            </Badge>
                          ))}
                        </Group>
                      </Table.Td>
                      <Table.Td>{w.sessionType ? <StatusBadge value={w.sessionType} /> : '—'}</Table.Td>
                      <Table.Td>
                        <Text size="sm">{w.hostName ?? '—'}</Text>
                        {w.machine.memoryPercent != null && w.state === 'ONLINE' && (
                          <Text size="xs" c={(w.machine.diskFreeMb ?? Infinity) < 2048 || w.machine.memoryPercent > 95 ? 'orange' : 'dimmed'}>
                            CPU {Math.round(w.machine.cpuPercent ?? 0)} %, memory {Math.round(w.machine.memoryPercent)} %
                            {w.machine.diskFreeMb != null && `, ${(w.machine.diskFreeMb / 1024).toFixed(1)} GB free`}
                          </Text>
                        )}
                      </Table.Td>
                      <Table.Td>
                        <Text size="sm">{w.agentVersion ?? '—'}</Text>
                      </Table.Td>
                      <Table.Td>
                        <Text size="sm">{formatDateTime(w.heartbeatAt)}</Text>
                      </Table.Td>
                    </Table.Tr>
                  ))}
                </Table.Tbody>
              </Table>
            </Table.ScrollContainer>
          )
        }
      </QueryState>
      <Modal opened={creating} onClose={() => setCreating(false)} title="New worker">
        <form
          onSubmit={(e) => {
            e.preventDefault()
            create.mutate(undefined)
          }}
        >
          <Stack>
            <TextInput label="Name" required value={form.name} onChange={(e) => setForm({ ...form, name: e.currentTarget.value })} />
            <TextInput
              label="Pool"
              description="Browser activities can be limited to a pool. Lowercase letters, digits and '-'."
              value={form.pool}
              onChange={(e) => setForm({ ...form, pool: e.currentTarget.value })}
            />
            <Textarea label="Description" value={form.description} onChange={(e) => setForm({ ...form, description: e.currentTarget.value })} />
            <Group justify="flex-end">
              <Button type="submit" loading={create.isPending}>
                Create and show key
              </Button>
            </Group>
          </Stack>
        </form>
      </Modal>
      <RegistrationKeyModal created={created} onClose={() => setCreated(null)} />
    </>
  )
}
