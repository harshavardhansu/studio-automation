import { ActionIcon, Anchor, Button, Drawer, Group, Modal, Switch, Table, Text, Title } from '@mantine/core'
import { IconPencil } from '@tabler/icons-react'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { Link } from 'react-router'
import { useApi } from '../api/client'
import { tenantApi } from '../api/hooks'
import type { Trigger, TriggerEvent } from '../api/types'
import { ButtonsHead, EmptyState, QueryState, StatusBadge, WideTable } from './common'
import { formatDateTime, useActionMutation } from './helpers'
import { inWords } from './schedule'
import { TriggerForm } from './TriggerForm'

function describe(t: Trigger): string {
  if (t.kind === 'COMPLETION') {
    return `After ${t.sourceAutomationName ?? 'automation'} ends ${t.sourceStatuses.join(' / ').toLowerCase()}`
  }
  if (t.scheduleType === 'ONCE') return `Once at ${formatDateTime(t.runAt)}`
  return `${inWords(t.cron ?? '')} (${t.timeZone})`
}

/** Schedules and completion triggers of one automation. */
export function TriggersPanel({ tenantId, automationId, canManage }: { tenantId: string; automationId: string; canManage: boolean }) {
  const api = useApi()
  const [creating, setCreating] = useState(false)
  const [changing, setChanging] = useState<Trigger | null>(null)
  const [history, setHistory] = useState<Trigger | null>(null)
  const key = ['tenant', tenantId, 'triggers', automationId]
  const triggers = useQuery({
    queryKey: key,
    queryFn: () => api.get<Trigger[]>(tenantApi(tenantId, `/triggers?automationId=${automationId}`)),
    refetchInterval: 15_000,
  })
  const events = useQuery({
    queryKey: [...key, 'events', history?.id],
    queryFn: () => api.get<TriggerEvent[]>(tenantApi(tenantId, `/triggers/${history?.id}/events`)),
    enabled: !!history,
  })
  const create = useActionMutation({
    action: (body: Record<string, unknown>) => api.post<Trigger>(tenantApi(tenantId, '/triggers'), body),
    invalidate: [key],
    successMessage: (t) => `Trigger ${t.name} created`,
    onSuccess: () => setCreating(false),
  })
  const save = useActionMutation({
    action: ({ trigger, body }: { trigger: Trigger; body: Record<string, unknown> }) =>
      api.put<Trigger>(tenantApi(tenantId, `/triggers/${trigger.id}`), { trigger: body, version: trigger.version }),
    invalidate: [key],
    successMessage: (t) => `Trigger ${t.name} saved`,
    onSuccess: () => setChanging(null),
  })
  const toggle = useActionMutation({
    action: (t: Trigger) => api.post<Trigger>(tenantApi(tenantId, `/triggers/${t.id}/${t.enabled ? 'disable' : 'enable'}`)),
    invalidate: [key],
    successMessage: (t) => `${t.name} ${t.enabled ? 'enabled' : 'disabled'}`,
  })

  return (
    <div>
      <Group justify="space-between" mb="sm">
        <Title order={2} size="h4">Schedules and triggers</Title>
        {canManage && (
          <Button size="xs" variant="light" onClick={() => setCreating(true)}>
            Add trigger
          </Button>
        )}
      </Group>
      <QueryState query={triggers}>
        {(items) =>
          items.length === 0 ? (
            <EmptyState>No schedules or triggers. This automation runs only when someone starts it.</EmptyState>
          ) : (
            <WideTable striped>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Name</Table.Th>
                  <Table.Th>When</Table.Th>
                  <Table.Th>Version</Table.Th>
                  <Table.Th>Next run</Table.Th>
                  <Table.Th>Enabled</Table.Th>
                  {canManage && <ButtonsHead />}
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {items.map((t) => (
                  <Table.Tr key={t.id}>
                    <Table.Td>
                      <Anchor size="sm" onClick={() => setHistory(t)}>
                        {t.name}
                      </Anchor>
                    </Table.Td>
                    <Table.Td>
                      <Text size="sm">{describe(t)}</Text>
                      {t.enabled && t.problem && (
                        <Text size="xs" c="orange">
                          Would not start: {t.problem}
                        </Text>
                      )}
                    </Table.Td>
                    <Table.Td>v{t.versionNumber}</Table.Td>
                    <Table.Td>
                      <Text size="sm">{t.kind === 'SCHEDULE' ? formatDateTime(t.nextFireAt) : 'On completion'}</Text>
                    </Table.Td>
                    <Table.Td>
                      <Switch aria-label={`${t.name} is enabled`} checked={t.enabled} disabled={!canManage || toggle.isPending} onChange={() => toggle.mutate(t)} />
                    </Table.Td>
                    {canManage && (
                      <Table.Td>
                        <ActionIcon variant="subtle" color="gray" aria-label={`Change ${t.name}`} onClick={() => setChanging(t)}>
                          <IconPencil size={16} />
                        </ActionIcon>
                      </Table.Td>
                    )}
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </WideTable>
          )
        }
      </QueryState>
      <Modal opened={creating} onClose={() => setCreating(false)} title="Add trigger" size="xl">
        <TriggerForm
          tenantId={tenantId}
          automationId={automationId}
          initial={null}
          submitting={create.isPending}
          onCancel={() => setCreating(false)}
          onSubmit={(body) => create.mutate(body)}
        />
      </Modal>
      <Modal opened={!!changing} onClose={() => setChanging(null)} title="Change trigger" size="xl">
        {changing && (
          <TriggerForm
            tenantId={tenantId}
            automationId={automationId}
            initial={changing}
            submitting={save.isPending}
            onCancel={() => setChanging(null)}
            onSubmit={(body) => save.mutate({ trigger: changing, body })}
          />
        )}
      </Modal>
      <Drawer opened={!!history} onClose={() => setHistory(null)} position="right" size="lg" title={history ? `${history.name} — history` : ''}>
        <QueryState query={events}>
          {(list) =>
            list.length === 0 ? (
              <EmptyState>No events yet.</EmptyState>
            ) : (
              <WideTable striped>
                <Table.Tbody>
                  {list.map((e, i) => (
                    <Table.Tr key={i}>
                      <Table.Td>
                        <StatusBadge value={e.event} />
                      </Table.Td>
                      <Table.Td>
                        <Text size="sm">{e.detail || (e.fireTime ? `Fire time ${formatDateTime(e.fireTime)}` : '')}</Text>
                        <Text size="xs" c="dimmed">
                          {formatDateTime(e.occurredAt)}
                        </Text>
                      </Table.Td>
                      <Table.Td>
                        {e.executionId && (
                          <Anchor component={Link} to={`/t/${tenantId}/executions/${e.executionId}`} size="sm">
                            Execution
                          </Anchor>
                        )}
                      </Table.Td>
                    </Table.Tr>
                  ))}
                </Table.Tbody>
              </WideTable>
            )
          }
        </QueryState>
      </Drawer>
    </div>
  )
}
