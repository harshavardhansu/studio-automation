import { Alert as Notice, Anchor, Badge, Button, Card, Group, Modal, Pagination, SegmentedControl, Stack, Table, Tabs, Text, Textarea } from '@mantine/core'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { Link, useSearchParams } from 'react-router'
import { useApi } from '../api/client'
import { tenantApi, useAccess, useTenantId } from '../api/hooks'
import { subjectLink, type Alert, type AlertKind, type AlertRule, type ServiceLevel, type Severity } from '../api/operations'
import type { Page } from '../api/types'
import { AlertRuleModal } from '../components/AlertRuleModal'
import { RowBar } from '../components/charts'
import { EmptyState, PageHeader, QueryState } from '../components/common'
import { formatDateTime, useActionMutation } from '../components/helpers'
import { ServiceLevelModal } from '../components/ServiceLevelModal'

const colors: Record<Severity, string> = { INFO: 'blue', WARNING: 'orange', CRITICAL: 'red' }
const DAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']

export function MonitoringPage() {
  const tenantId = useTenantId()
  const { permissions } = useAccess(tenantId)
  const [params, setParams] = useSearchParams()
  const canManage = permissions.canAnywhere('monitor:manage')
  return (
    <>
      <PageHeader title="Monitoring" description="Problems the platform found, the rules it looks with, and what was promised for automations." />
      <Tabs value={params.get('tab') ?? 'alerts'} onChange={(tab) => setParams(tab && tab !== 'alerts' ? { tab } : {}, { replace: true })} keepMounted={false}>
        <Tabs.List mb="md">
          <Tabs.Tab value="alerts">Alerts</Tabs.Tab>
          <Tabs.Tab value="rules">Rules</Tabs.Tab>
          <Tabs.Tab value="levels">Service levels</Tabs.Tab>
        </Tabs.List>
        <Tabs.Panel value="alerts">
          <AlertsTab tenantId={tenantId} />
        </Tabs.Panel>
        <Tabs.Panel value="rules">
          <RulesTab tenantId={tenantId} canManage={canManage} />
        </Tabs.Panel>
        <Tabs.Panel value="levels">
          <LevelsTab tenantId={tenantId} canManage={canManage} />
        </Tabs.Panel>
      </Tabs>
    </>
  )
}

/** What became of the automation an alert started. */
function ActionResult({ tenantId, text }: { tenantId: string; text: string }) {
  let executionId: string | undefined
  try {
    executionId = (JSON.parse(text) as { executionId?: string }).executionId
  } catch {
    executionId = undefined
  }
  return executionId ? (
    <Anchor component={Link} to={`/t/${tenantId}/executions/${executionId}`} size="xs">
      Started an automation
    </Anchor>
  ) : (
    <Text size="xs" c="dimmed">
      {text}
    </Text>
  )
}

function AlertsTab({ tenantId }: { tenantId: string }) {
  const api = useApi()
  const [status, setStatus] = useState<'CURRENT' | 'RESOLVED'>('CURRENT')
  const [page, setPage] = useState(1)
  const [handling, setHandling] = useState<{ alert: Alert; close: boolean } | null>(null)
  const [comment, setComment] = useState('')
  const alerts = useQuery({
    queryKey: ['tenant', tenantId, 'alerts', status, page],
    queryFn: () => api.get<Page<Alert>>(tenantApi(tenantId, `/alerts?status=${status}&page=${page - 1}`)),
    refetchInterval: 15_000,
  })
  const handle = useActionMutation({
    action: () => api.post<Alert>(tenantApi(tenantId, `/alerts/${handling?.alert.id}/${handling?.close ? 'closure' : 'acknowledgement'}`), { comment }),
    invalidate: [['tenant', tenantId, 'alerts']],
    successMessage: (a) => (a.status === 'RESOLVED' ? 'Alert closed' : 'Everybody sees that you take care of it'),
    onSuccess: () => setHandling(null),
  })
  const begin = (alert: Alert, close: boolean) => {
    setComment(alert.comment)
    setHandling({ alert, close })
  }
  return (
    <>
      <SegmentedControl
        mb="md"
        data={[
          { value: 'CURRENT', label: 'Open' },
          { value: 'RESOLVED', label: 'Closed' },
        ]}
        value={status}
        onChange={(value) => {
          setStatus(value as 'CURRENT' | 'RESOLVED')
          setPage(1)
        }}
      />
      <QueryState query={alerts}>
        {(p) =>
          p.items.length === 0 ? (
            <EmptyState>{status === 'CURRENT' ? 'No open alerts. Problems are only found if there are rules for them.' : 'No closed alerts.'}</EmptyState>
          ) : (
            <Stack gap="sm">
              {p.items.map((a) => {
                const link = subjectLink(tenantId, a)
                return (
                  <Card key={a.id} withBorder padding="md">
                    <Group justify="space-between" align="flex-start" wrap="nowrap">
                      <Stack gap={4}>
                        <Group gap="xs">
                          <Badge color={colors[a.severity]} variant="light">
                            {a.severity}
                          </Badge>
                          <Text size="sm" fw={600}>
                            {a.ruleName}:{' '}
                            {link ? (
                              <Anchor component={Link} to={link} inherit>
                                {a.subjectName}
                              </Anchor>
                            ) : (
                              a.subjectName
                            )}
                          </Text>
                        </Group>
                        <Text size="sm">{a.message}</Text>
                        <Text size="xs" c="dimmed">
                          Since {formatDateTime(a.openedAt)}
                          {a.acknowledgedBy && ` · ${a.acknowledgedBy} takes care`}
                          {a.resolvedAt && ` · closed ${formatDateTime(a.resolvedAt)} ${a.resolvedBy ? `by ${a.resolvedBy}` : 'because the problem was gone'}`}
                        </Text>
                        {a.comment && <Text size="sm">{a.comment}</Text>}
                        {a.actionResult && <ActionResult tenantId={tenantId} text={a.actionResult} />}
                      </Stack>
                      <Group gap="xs" wrap="nowrap">
                        {a.allowedActions.includes('ACKNOWLEDGE') && (
                          <Button size="xs" variant="light" onClick={() => begin(a, false)}>
                            Take care
                          </Button>
                        )}
                        {a.allowedActions.includes('CLOSE') && (
                          <Button size="xs" variant="light" onClick={() => begin(a, true)}>
                            Close
                          </Button>
                        )}
                      </Group>
                    </Group>
                  </Card>
                )
              })}
              {p.totalItems > p.size && <Pagination total={Math.ceil(p.totalItems / p.size)} value={page} onChange={setPage} />}
            </Stack>
          )
        }
      </QueryState>
      <Modal opened={handling !== null} onClose={() => setHandling(null)} title={handling?.close ? 'Close the alert' : 'Take care of the alert'}>
        <Stack>
          <Text size="sm">
            {handling?.close
              ? 'The platform cannot see whether this problem is solved. Say what you found.'
              : 'The alert closes by itself when the problem is gone, or somebody closes it.'}
          </Text>
          <Textarea label="Comment" required={handling?.close} value={comment} onChange={(e) => setComment(e.currentTarget.value)} maxLength={1000} autosize minRows={2} data-autofocus />
          <Group justify="flex-end">
            <Button variant="default" onClick={() => setHandling(null)}>
              Cancel
            </Button>
            <Button disabled={handling?.close && !comment.trim()} loading={handle.isPending} onClick={() => handle.mutate(undefined)}>
              {handling?.close ? 'Close alert' : 'I take care'}
            </Button>
          </Group>
        </Stack>
      </Modal>
    </>
  )
}

function RulesTab({ tenantId, canManage }: { tenantId: string; canManage: boolean }) {
  const api = useApi()
  const [editing, setEditing] = useState<AlertRule | 'new' | null>(null)
  const rules = useQuery({
    queryKey: ['tenant', tenantId, 'alert-rules'],
    queryFn: () => api.get<AlertRule[]>(tenantApi(tenantId, '/alert-rules')),
    refetchInterval: 30_000,
  })
  const kinds = useQuery({ queryKey: ['tenant', tenantId, 'alert-kinds'], queryFn: () => api.get<AlertKind[]>(tenantApi(tenantId, '/alert-kinds')) })
  const settings = (r: AlertRule) => {
    const kind = kinds.data?.find((k) => k.code === r.kind)
    return [r.automationName, kind?.thresholdLabel && `${kind.thresholdLabel}: ${r.threshold}`, kind?.minutesLabel && `${kind.minutesLabel}: ${r.minutes}`].filter(Boolean).join(' · ')
  }
  const recommend = useActionMutation({
    action: () => api.post<AlertRule[]>(tenantApi(tenantId, '/alert-rules/recommended')),
    invalidate: [['tenant', tenantId, 'alert-rules']],
    successMessage: 'The usual rules are in place',
  })
  return (
    <>
      {canManage && (
        <Group justify="flex-end" mb="sm">
          <Button variant="default" loading={recommend.isPending} onClick={() => recommend.mutate(undefined)}>
            Add the usual rules
          </Button>
          <Button onClick={() => setEditing('new')}>New rule</Button>
        </Group>
      )}
      <QueryState query={rules}>
        {(items) =>
          items.length === 0 ? (
            <EmptyState>No rules yet, so nobody is told about problems.</EmptyState>
          ) : (
            <Table.ScrollContainer minWidth={700}>
              <Table striped>
                <Table.Thead>
                  <Table.Tr>
                    <Table.Th>Rule</Table.Th>
                    <Table.Th>Looks for</Table.Th>
                    <Table.Th>Severity</Table.Th>
                    <Table.Th>Open alerts</Table.Th>
                    <Table.Th>Last look</Table.Th>
                    <Table.Th />
                  </Table.Tr>
                </Table.Thead>
                <Table.Tbody>
                  {items.map((r) => (
                    <Table.Tr key={r.id} style={{ opacity: r.enabled ? 1 : 0.6 }}>
                      <Table.Td>
                        <Text size="sm" fw={500}>
                          {r.name}
                        </Text>
                        {!r.enabled && (
                          <Text size="xs" c="dimmed">
                            switched off
                          </Text>
                        )}
                      </Table.Td>
                      <Table.Td>
                        <Text size="sm">{r.kindLabel}</Text>
                        <Text size="xs" c="dimmed">
                          {settings(r)}
                        </Text>
                      </Table.Td>
                      <Table.Td>
                        <Badge color={colors[r.severity]} variant="light">
                          {r.severity}
                        </Badge>
                      </Table.Td>
                      <Table.Td>{r.openAlerts}</Table.Td>
                      <Table.Td>
                        <Text size="sm">{formatDateTime(r.lastCheckedAt)}</Text>
                        {r.lastError && (
                          <Text size="xs" c="red">
                            {r.lastError}
                          </Text>
                        )}
                      </Table.Td>
                      <Table.Td>
                        {canManage && (
                          <Button size="xs" variant="subtle" onClick={() => setEditing(r)}>
                            Change
                          </Button>
                        )}
                      </Table.Td>
                    </Table.Tr>
                  ))}
                </Table.Tbody>
              </Table>
            </Table.ScrollContainer>
          )
        }
      </QueryState>
      {editing && <AlertRuleModal tenantId={tenantId} rule={editing === 'new' ? null : editing} onClose={() => setEditing(null)} />}
    </>
  )
}

function LevelsTab({ tenantId, canManage }: { tenantId: string; canManage: boolean }) {
  const api = useApi()
  const [editing, setEditing] = useState<ServiceLevel | 'new' | null>(null)
  const levels = useQuery({
    queryKey: ['tenant', tenantId, 'service-levels'],
    queryFn: () => api.get<ServiceLevel[]>(tenantApi(tenantId, '/service-levels')),
  })
  return (
    <>
      {canManage && (
        <Group justify="flex-end" mb="sm">
          <Button onClick={() => setEditing('new')}>New service level</Button>
        </Group>
      )}
      <QueryState query={levels}>
        {(items) =>
          items.length === 0 ? (
            <EmptyState>Nothing was promised yet. A service level says how long an automation may take.</EmptyState>
          ) : (
            <Table.ScrollContainer minWidth={800}>
              <Table striped>
                <Table.Thead>
                  <Table.Tr>
                    <Table.Th>Automation</Table.Th>
                    <Table.Th>Promise</Table.Th>
                    <Table.Th w={280}>On time in the last 30 days</Table.Th>
                    <Table.Th />
                  </Table.Tr>
                </Table.Thead>
                <Table.Tbody>
                  {items.map((l) => {
                    const share = l.counted ? (100 * l.onTime) / l.counted : null
                    return (
                      <Table.Tr key={l.id}>
                        <Table.Td>
                          <Anchor component={Link} to={`/t/${tenantId}/automations/${l.automationId}`} size="sm">
                            {l.automationName}
                          </Anchor>
                          <Text size="xs" c="dimmed">
                            {l.environmentName ?? 'every environment'}
                          </Text>
                        </Table.Td>
                        <Table.Td>
                          <Text size="sm">
                            {l.targetPercent} % within {l.maxMinutes} minute{l.maxMinutes === 1 ? "" : "s"}
                          </Text>
                          {l.dueTime && (
                            <Text size="xs" c="dimmed">
                              Done by {l.dueTime.slice(0, 5)} on {l.dueWeekdays.map((d) => DAYS[d - 1]).join(', ')} ({l.timeZone})
                            </Text>
                          )}
                        </Table.Td>
                        <Table.Td>
                          {share === null ? (
                            <Text size="sm" c="dimmed">
                              no executions
                            </Text>
                          ) : (
                            <Group wrap="nowrap" gap="sm">
                              <Text size="sm" w={110} style={{ fontVariantNumeric: 'tabular-nums' }}>
                                {share.toFixed(1)} % of {l.counted}
                              </Text>
                              <div style={{ flex: 1 }}>
                                <RowBar share={share} target={l.targetPercent} bad={share < l.targetPercent} label={`${share.toFixed(1)} percent on time, promised ${l.targetPercent} percent`} />
                              </div>
                            </Group>
                          )}
                        </Table.Td>
                        <Table.Td>
                          {canManage && (
                            <Button size="xs" variant="subtle" onClick={() => setEditing(l)}>
                              Change
                            </Button>
                          )}
                        </Table.Td>
                      </Table.Tr>
                    )
                  })}
                </Table.Tbody>
              </Table>
            </Table.ScrollContainer>
          )
        }
      </QueryState>
      <Notice mt="md" color="gray">
        Cancelled executions do not count. The dashed line marks what was promised. To be told about a breach, add a rule of the kind “Service level”.
      </Notice>
      {editing && <ServiceLevelModal tenantId={tenantId} level={editing === 'new' ? null : editing} onClose={() => setEditing(null)} />}
    </>
  )
}
