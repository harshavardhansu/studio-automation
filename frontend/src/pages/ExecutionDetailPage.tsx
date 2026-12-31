import {
  Alert,
  Anchor,
  Breadcrumbs,
  Button,
  Card,
  Code,
  Group,
  Modal,
  SimpleGrid,
  Stack,
  Table,
  Tabs,
  Text,
  Textarea,
  Menu,
  Timeline,
} from '@mantine/core'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router'
import { useApi } from '../api/client'
import { tenantApi, useAccess, useTenantId } from '../api/hooks'
import type { Execution, ExecutionDetail, ExecutionLog, ExecutionStep } from '../api/types'
import { EmptyState, OwnWord, PageHeader, QueryState, StatusBadge, WideTable } from '../components/common'
import { formatDateTime, useActionMutation } from '../components/helpers'
import { RunExecutionModal } from '../components/RunExecutionModal'
import { formatDuration, triggerLabel } from '../components/executions'
import { EvidencePanel } from '../components/EvidencePanel'
import { Explanation } from '../components/Explanation'

const TERMINAL = ['SUCCEEDED', 'FAILED', 'CANCELLED', 'TIMED_OUT', 'UNKNOWN', 'NEEDS_REVIEW']

function Field({ label, children }: { label: string; children: React.ReactNode }) {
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

function JsonBlock({ value }: { value: unknown }) {
  return (
    <Code block tabIndex={0} style={{ maxHeight: 320, overflow: 'auto' }}>
      {JSON.stringify(value, null, 2)}
    </Code>
  )
}

function StepsTable({ steps }: { steps: ExecutionStep[] }) {
  const [open, setOpen] = useState<ExecutionStep | null>(null)
  if (steps.length === 0) return <EmptyState>No steps yet. The engine has not run this execution.</EmptyState>
  return (
    <>
      <WideTable minWidth={760} striped highlightOnHover>
        <Table.Thead>
          <Table.Tr>
            <Table.Th>#</Table.Th>
            <Table.Th>Activity</Table.Th>
            <Table.Th>Status</Table.Th>
            <Table.Th>Detail</Table.Th>
            <Table.Th>Context</Table.Th>
            <Table.Th>Time</Table.Th>
          </Table.Tr>
        </Table.Thead>
        <Table.Tbody>
          {steps.map((s) => (
            <Table.Tr key={s.key} style={{ cursor: 'pointer' }} onClick={() => setOpen(s)}>
              <Table.Td>{s.seq}</Table.Td>
              <Table.Td style={{ paddingLeft: 12 + s.depth * 16 }}>
                <Text size="sm">{s.label}</Text>
                <Text size="xs" c="dimmed">
                  {s.nodeType}
                  {s.depth > 0 ? ` · ${s.workflow}` : ''}
                </Text>
              </Table.Td>
              <Table.Td>
                <StatusBadge value={s.status} />
              </Table.Td>
              <Table.Td>
                <Text size="sm" c={s.error ? 'red' : undefined} lineClamp={2}>
                  {s.error ? `${s.error.code}: ${s.error.message}` : (s.detail ?? '—')}
                </Text>
              </Table.Td>
              <Table.Td>
                <Text size="xs" c="dimmed">
                  {s.context || '—'}
                </Text>
              </Table.Td>
              <Table.Td>
                <Text size="xs">{s.durationMicros < 1000 ? `${s.durationMicros} µs` : `${(s.durationMicros / 1000).toFixed(1)} ms`}</Text>
              </Table.Td>
            </Table.Tr>
          ))}
        </Table.Tbody>
      </WideTable>
      <Modal opened={!!open} onClose={() => setOpen(null)} title={open ? `${open.seq}. ${open.label}` : ''} size="lg">
        {open && (
          <Stack gap="sm">
            <Group gap="xs">
              <StatusBadge value={open.status} />
              {open.port && <OwnWord>→ {open.port}</OwnWord>}
            </Group>
            <Field label="Key">
              <Code>{open.key}</Code>
            </Field>
            {open.detail && <Field label="Detail">{open.detail}</Field>}
            {open.error && (
              <Alert color="red" title={open.error.code}>
                {open.error.message}
              </Alert>
            )}
            <Text size="sm" fw={500}>
              Variables after this step
            </Text>
            <JsonBlock value={open.variables} />
            <Text size="xs" c="dimmed">
              Started {formatDateTime(open.startedAt)} · last updated {formatDateTime(open.updatedAt)}
            </Text>
          </Stack>
        )}
      </Modal>
    </>
  )
}

function LogsTable({ logs }: { logs: ExecutionLog[] }) {
  if (logs.length === 0) return <EmptyState>No log entries. Log activities write here.</EmptyState>
  const color = { INFO: undefined, WARN: 'orange', ERROR: 'red' } as const
  return (
    <WideTable striped>
      <Table.Thead>
        <Table.Tr>
          <Table.Th>Step</Table.Th>
          <Table.Th>Level</Table.Th>
          <Table.Th>Message</Table.Th>
          <Table.Th>Logged</Table.Th>
        </Table.Tr>
      </Table.Thead>
      <Table.Tbody>
        {logs.map((l, i) => (
          <Table.Tr key={i}>
            <Table.Td>{l.seq}</Table.Td>
            <Table.Td>
              <Text size="sm" c={color[l.level]}>
                {l.level}
              </Text>
            </Table.Td>
            <Table.Td>
              <Text size="sm" ff="monospace" style={{ whiteSpace: 'pre-wrap' }}>
                {l.message}
              </Text>
            </Table.Td>
            <Table.Td>
              <Text size="xs">{formatDateTime(l.loggedAt)}</Text>
            </Table.Td>
          </Table.Tr>
        ))}
      </Table.Tbody>
    </WideTable>
  )
}

export function ExecutionDetailPage() {
  const tenantId = useTenantId()
  const { executionId = '' } = useParams()
  const api = useApi()
  const navigate = useNavigate()
  const { permissions } = useAccess(tenantId)
  const [cancelling, setCancelling] = useState(false)
  const [reason, setReason] = useState('')
  const [holding, setHolding] = useState(false)
  const [changing, setChanging] = useState(false)
  const [holdReason, setHoldReason] = useState('')
  const key = ['tenant', tenantId, 'executions', executionId]
  const live = (d: ExecutionDetail | undefined) => (d && TERMINAL.includes(d.execution.status) ? false : 2000)

  const detail = useQuery({
    queryKey: key,
    queryFn: () => api.get<ExecutionDetail>(tenantApi(tenantId, `/executions/${executionId}`)),
    refetchInterval: (q) => live(q.state.data),
  })
  const running = !!detail.data && !TERMINAL.includes(detail.data.execution.status)
  // Until they were asked for once more after the end. What came last would be missing otherwise.
  const untilTheEnd = ({ state }: { state: { dataUpdatedAt: number; error: unknown } }) =>
    running || (detail.data && !state.error && state.dataUpdatedAt <= detail.dataUpdatedAt) ? 2000 : false
  const steps = useQuery({
    queryKey: [...key, 'steps'],
    queryFn: () => api.get<ExecutionStep[]>(tenantApi(tenantId, `/executions/${executionId}/steps`)),
    refetchInterval: untilTheEnd,
  })
  const logs = useQuery({
    queryKey: [...key, 'logs'],
    queryFn: () => api.get<ExecutionLog[]>(tenantApi(tenantId, `/executions/${executionId}/logs`)),
    refetchInterval: untilTheEnd,
  })

  const invalidate = [['tenant', tenantId, 'executions'], ['tenant', tenantId, 'notifications']]
  const act = useActionMutation({
    action: (action: 'pause' | 'resume') => api.post<Execution>(tenantApi(tenantId, `/executions/${executionId}/${action}`)),
    invalidate,
    successMessage: (e) => (e.paused ? 'Execution paused' : 'Execution resumed'),
  })
  const cancel = useActionMutation({
    action: () => api.post<Execution>(tenantApi(tenantId, `/executions/${executionId}/cancel`), { reason }),
    invalidate,
    successMessage: 'Execution cancelled',
    onSuccess: () => setCancelling(false),
  })
  const hold = useActionMutation({
    action: (place: boolean) =>
      place ? api.put<void>(tenantApi(tenantId, `/executions/${executionId}/hold`), { reason: holdReason }) : api.del(tenantApi(tenantId, `/executions/${executionId}/hold`)),
    invalidate,
    successMessage: 'Saved',
    onSuccess: () => setHolding(false),
  })
  const rerun = useActionMutation({
    action: () => api.post<Execution>(tenantApi(tenantId, `/executions/${executionId}/rerun`)),
    invalidate,
    successMessage: 'Re-run started',
    onSuccess: (e) => navigate(`/t/${tenantId}/executions/${e.id}`),
  })

  return (
    <QueryState query={detail} page="Execution">
      {({ execution: e, transitions, waits }) => (
        <>
          <Breadcrumbs mb="sm">
            <Anchor component={Link} to={`/t/${tenantId}/executions`} size="sm">
              Executions
            </Anchor>
            <Text size="sm" ff="monospace">
              {e.id}
            </Text>
          </Breadcrumbs>
          <PageHeader
            title={`${e.automationName} v${e.versionNumber}`}
            actions={
              <>
                <StatusBadge value={e.status} />
                {e.paused && <StatusBadge value="PAUSED" />}
                {e.allowedActions.includes('PAUSE') && (
                  <Button variant="default" onClick={() => act.mutate('pause')} loading={act.isPending}>
                    Pause
                  </Button>
                )}
                {e.allowedActions.includes('RESUME') && (
                  <Button variant="default" onClick={() => act.mutate('resume')} loading={act.isPending}>
                    Resume
                  </Button>
                )}
                {e.allowedActions.includes('CANCEL') && (
                  <Button color="red" variant="light" onClick={() => setCancelling(true)}>
                    Cancel
                  </Button>
                )}
                <Menu position="bottom-end">
                  <Menu.Target>
                    <Button variant="default">More</Button>
                  </Menu.Target>
                  <Menu.Dropdown>
                    {e.allowedActions.includes('RERUN') && <Menu.Item onClick={() => setChanging(true)}>Run with other inputs…</Menu.Item>}
                    <Menu.Item onClick={() => void api.download(tenantApi(tenantId, `/executions/${e.id}/evidence-package`), `execution-${e.id}.zip`)}>Download everything as evidence</Menu.Item>
                    {permissions.can('governance:manage') && !e.purgedAt && (
                      <Menu.Item onClick={() => (e.holdReason ? hold.mutate(false) : setHolding(true))}>{e.holdReason ? 'End the hold' : 'Keep the details (hold)'}</Menu.Item>
                    )}
                  </Menu.Dropdown>
                </Menu>
                {e.allowedActions.includes('RERUN') && (
                  <Button onClick={() => rerun.mutate(undefined)} loading={rerun.isPending}>
                    Re-run
                  </Button>
                )}
              </>
            }
          />
          <Stack gap="lg">
            {e.holdReason && <Alert color="blue">The details are kept, also when the retention rules would delete them: {e.holdReason}</Alert>}
            {e.purgedAt && <Alert color="gray">The retention rules deleted the details on {formatDateTime(e.purgedAt)}. What ran when, and how it ended, is kept.</Alert>}
            {e.error && (
              <Alert color={e.status === 'CANCELLED' ? 'gray' : 'red'} title={e.error.code}>
                <Text size="sm">{e.error.message}</Text>
                {e.error.problems && e.error.problems.length > 1 && (
                  <ul style={{ margin: '8px 0 0', paddingLeft: 18 }}>
                    {e.error.problems.map((p) => (
                      <li key={p}>
                        <Text size="sm">{p}</Text>
                      </li>
                    ))}
                  </ul>
                )}
                {e.error.nodeId && (
                  <Text size="xs" mt={4}>
                    At activity <Code>{e.error.nodeId}</Code>
                  </Text>
                )}
              </Alert>
            )}
            {e.error && e.endedAt && <Explanation tenantId={tenantId} execution={e} />}
            {waits.some((w) => (w.kind === 'APPROVAL' || w.kind === 'REVIEW') && w.status === 'PENDING') && (
              <Alert color="yellow" title="Waiting for a decision">
                {waits
                  .filter((w) => (w.kind === 'APPROVAL' || w.kind === 'REVIEW') && w.status === 'PENDING')
                  .map((w) => String(w.request.title ?? w.label))
                  .join(', ')}{' '}
                — approvers decide in{' '}
                <Anchor component={Link} to={`/t/${tenantId}/approvals`} inherit>
                  Approvals
                </Anchor>
                .
              </Alert>
            )}
            <Card withBorder padding="lg">
              <SimpleGrid cols={{ base: 1, sm: 2, md: 4 }} spacing="md">
                <Field label="Automation">
                  <Anchor component={Link} to={`/t/${tenantId}/automations/${e.automationId}`} inherit>
                    {e.automationName}
                  </Anchor>
                </Field>
                <Field label="Trigger">
                  {triggerLabel(e)}
                  {e.rerunOf && (
                    <>
                      {' of '}
                      <Anchor component={Link} to={`/t/${tenantId}/executions/${e.rerunOf}`} inherit ff="monospace">
                        {e.rerunOf.slice(-12)}
                      </Anchor>
                    </>
                  )}
                  {e.chainDepth > 0 && ` (chain depth ${e.chainDepth})`}
                </Field>
                <Field label="Environment">{e.environmentName ?? 'Default configuration'}</Field>
                <Field label="Priority">{e.priority}</Field>
                <Field label="Created">{formatDateTime(e.createdAt)}</Field>
                <Field label="Started">{formatDateTime(e.startedAt)}</Field>
                <Field label="Ended">{formatDateTime(e.endedAt)}</Field>
                <Field label="Duration">{formatDuration(e.durationMillis)}</Field>
                {e.deadlineAt && <Field label="Time limit">{formatDateTime(e.deadlineAt)}</Field>}
                <Field label="Engine replays">{e.replays}</Field>
                {e.traceParent && (
                  <Field label="Trace">
                    <Text size="xs" ff="monospace">
                      {e.traceParent.split('-')[1]}
                    </Text>
                  </Field>
                )}
              </SimpleGrid>
            </Card>
            <SimpleGrid cols={{ base: 1, md: 2 }}>
              <div>
                <Text fw={500} mb={4}>
                  Inputs
                </Text>
                <JsonBlock value={e.inputs} />
              </div>
              <div>
                <Text fw={500} mb={4}>
                  Outputs
                </Text>
                {e.outputs ? <JsonBlock value={e.outputs} /> : <Text size="sm" c="dimmed">None yet.</Text>}
              </div>
            </SimpleGrid>

            <Tabs defaultValue="steps" keepMounted={false}>
              <Tabs.List>
                <Tabs.Tab value="steps">Steps {steps.data ? `(${steps.data.length})` : ''}</Tabs.Tab>
                <Tabs.Tab value="logs">Logs {logs.data ? `(${logs.data.length})` : ''}</Tabs.Tab>
                <Tabs.Tab value="timeline">Lifecycle ({transitions.length})</Tabs.Tab>
                <Tabs.Tab value="waits">Waits ({waits.length})</Tabs.Tab>
                <Tabs.Tab value="evidence">Workers & evidence</Tabs.Tab>
              </Tabs.List>
              <Tabs.Panel value="steps" pt="md">
                <QueryState query={steps}>{(s) => <StepsTable steps={s} />}</QueryState>
              </Tabs.Panel>
              <Tabs.Panel value="logs" pt="md">
                <QueryState query={logs}>{(l) => <LogsTable logs={l} />}</QueryState>
              </Tabs.Panel>
              <Tabs.Panel value="timeline" pt="md">
                <Timeline bulletSize={14} lineWidth={2}>
                  {transitions.map((t, i) => (
                    <Timeline.Item
                      key={i}
                      title={
                        <Group gap={6}>
                          <StatusBadge value={t.toStatus} />
                          {t.fromStatus === t.toStatus && <Text size="xs" c="dimmed">(action)</Text>}
                        </Group>
                      }
                    >
                      <Text size="sm">{t.reason}</Text>
                      <Text size="xs" c="dimmed">
                        {formatDateTime(t.occurredAt)} · {t.actor}
                      </Text>
                    </Timeline.Item>
                  ))}
                </Timeline>
              </Tabs.Panel>
              <Tabs.Panel value="waits" pt="md">
                {waits.length === 0 ? (
                  <EmptyState>No timers, approvals or deadlines.</EmptyState>
                ) : (
                  <WideTable striped>
                    <Table.Thead>
                      <Table.Tr>
                        <Table.Th>Kind</Table.Th>
                        <Table.Th>Activity</Table.Th>
                        <Table.Th>Status</Table.Th>
                        <Table.Th>Due</Table.Th>
                        <Table.Th>Resolution</Table.Th>
                      </Table.Tr>
                    </Table.Thead>
                    <Table.Tbody>
                      {waits.map((w) => (
                        <Table.Tr key={w.id}>
                          <Table.Td>{w.kind}</Table.Td>
                          <Table.Td>
                            <Text size="sm">{w.label || w.nodeId}</Text>
                            <Text size="xs" c="dimmed" ff="monospace">
                              {w.key}
                            </Text>
                          </Table.Td>
                          <Table.Td>
                            <StatusBadge value={w.status} />
                          </Table.Td>
                          <Table.Td>
                            <Text size="sm">{formatDateTime(w.dueAt)}</Text>
                          </Table.Td>
                          <Table.Td>
                            <Text size="sm">
                              {w.resolution && w.kind === 'REVIEW'
                                ? `${String(w.resolution.status)}${w.resolution.reviewed ? ` by ${String(w.resolution.decidedBy)}` : ' without a review'}`
                                : w.resolution && 'decision' in w.resolution
                                ? `${String(w.resolution.decision)} by ${String(w.resolution.decidedBy)}${w.resolution.comment ? `: ${String(w.resolution.comment)}` : ''}`
                                : w.resolvedAt
                                  ? `Fired ${formatDateTime(w.resolvedAt)}`
                                  : '—'}
                            </Text>
                          </Table.Td>
                        </Table.Tr>
                      ))}
                    </Table.Tbody>
                  </WideTable>
                )}
              </Tabs.Panel>
              <Tabs.Panel value="evidence" pt="md">
                <EvidencePanel tenantId={tenantId} executionId={executionId} />
              </Tabs.Panel>
            </Tabs>
          </Stack>

          {changing && <RunExecutionModal opened like={e} tenantId={tenantId} automationId={e.automationId} automationName={e.automationName} onClose={() => setChanging(false)} />}
          <Modal opened={holding} onClose={() => setHolding(false)} title="Keep the details">
            <Stack>
              <Text size="sm">The retention rules do not delete this execution's details until somebody ends the hold.</Text>
              <Textarea label="Reason" required value={holdReason} onChange={(ev) => setHoldReason(ev.currentTarget.value)} maxLength={500} data-autofocus />
              <Group justify="flex-end">
                <Button variant="default" onClick={() => setHolding(false)}>
                  Cancel
                </Button>
                <Button disabled={!holdReason.trim()} loading={hold.isPending} onClick={() => hold.mutate(true)}>
                  Keep
                </Button>
              </Group>
            </Stack>
          </Modal>
          <Modal opened={cancelling} onClose={() => setCancelling(false)} title="Cancel execution">
            <Stack>
              <Text size="sm">The execution stops at once. Pending timers and approvals are cancelled. This cannot be undone.</Text>
              <Textarea label="Reason (optional)" value={reason} onChange={(ev) => setReason(ev.currentTarget.value)} maxLength={500} />
              <Group justify="flex-end">
                <Button variant="default" onClick={() => setCancelling(false)}>
                  Keep running
                </Button>
                <Button color="red" onClick={() => cancel.mutate(undefined)} loading={cancel.isPending}>
                  Cancel execution
                </Button>
              </Group>
            </Stack>
          </Modal>
        </>
      )}
    </QueryState>
  )
}
