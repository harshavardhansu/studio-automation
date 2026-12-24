import {
  Anchor,
  Button,
  Drawer,
  Group,
  JsonInput,
  Modal,
  MultiSelect,
  SegmentedControl,
  Select,
  Stack,
  Switch,
  Table,
  TagsInput,
  Text,
  TextInput,
  Title,
} from '@mantine/core'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { Link } from 'react-router'
import { useApi } from '../api/client'
import { tenantApi } from '../api/hooks'
import type { Automation, AutomationVersion, Environment, Page, Trigger, TriggerEvent } from '../api/types'
import { EmptyState, QueryState, StatusBadge } from './common'
import { formatDateTime, useActionMutation } from './helpers'

const END_STATUSES = ['SUCCEEDED', 'FAILED', 'CANCELLED', 'TIMED_OUT', 'NEEDS_REVIEW']
const ZONES = typeof Intl.supportedValuesOf === 'function' ? Intl.supportedValuesOf('timeZone') : ['UTC']

function describe(t: Trigger): string {
  if (t.kind === 'COMPLETION') {
    return `After ${t.sourceAutomationName ?? 'automation'} ends ${t.sourceStatuses.join(' / ').toLowerCase()}`
  }
  if (t.scheduleType === 'ONCE') return `Once at ${formatDateTime(t.runAt)}`
  return `Cron ${t.cron?.replace(/^0 /, '')} (${t.timeZone})`
}

function TriggerForm({
  tenantId,
  automationId,
  submitting,
  onSubmit,
  onCancel,
}: {
  tenantId: string
  automationId: string
  submitting: boolean
  onSubmit: (body: Record<string, unknown>) => void
  onCancel: () => void
}) {
  const api = useApi()
  const [kind, setKind] = useState<'SCHEDULE' | 'COMPLETION'>('SCHEDULE')
  const [scheduleType, setScheduleType] = useState<'CRON' | 'ONCE'>('CRON')
  const [name, setName] = useState('')
  const [versionNumber, setVersionNumber] = useState<string | null>(null)
  const [environmentId, setEnvironmentId] = useState<string | null>(null)
  const [cron, setCron] = useState('0 9 * * 1-5')
  const [timeZone, setTimeZone] = useState<string>(Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC')
  const [runAt, setRunAt] = useState('')
  const [excluded, setExcluded] = useState<string[]>([])
  const [misfire, setMisfire] = useState<'SKIP' | 'RUN_ONCE'>('SKIP')
  const [source, setSource] = useState<string | null>(null)
  const [statuses, setStatuses] = useState<string[]>(['SUCCEEDED'])
  const [upstream, setUpstream] = useState('')
  const [inputs, setInputs] = useState('{}')

  const versions = useQuery({
    queryKey: ['tenant', tenantId, 'automations', automationId, 'versions'],
    queryFn: () => api.get<AutomationVersion[]>(tenantApi(tenantId, `/automations/${automationId}/versions`)),
  })
  const environments = useQuery({
    queryKey: ['tenant', tenantId, 'environments'],
    queryFn: () => api.get<Environment[]>(tenantApi(tenantId, '/environments')),
  })
  const automations = useQuery({
    queryKey: ['tenant', tenantId, 'automations', 'all'],
    queryFn: () => api.get<Page<Automation>>(tenantApi(tenantId, '/automations?size=200')),
    enabled: kind === 'COMPLETION',
  })
  const preview = useQuery({
    queryKey: ['tenant', tenantId, 'cron-preview', cron, timeZone],
    queryFn: () => api.post<string[]>(tenantApi(tenantId, '/triggers/cron-preview'), { cron, timeZone }),
    enabled: kind === 'SCHEDULE' && scheduleType === 'CRON' && cron.trim().length > 0,
    retry: false,
  })

  let parsedInputs: Record<string, unknown> | null = null
  try {
    const v: unknown = JSON.parse(inputs || '{}')
    if (v && typeof v === 'object' && !Array.isArray(v)) parsedInputs = v as Record<string, unknown>
  } catch {
    parsedInputs = null
  }

  const submit = () =>
    onSubmit({
      name,
      automationId,
      versionNumber: Number(versionNumber),
      environmentId,
      kind,
      inputs: parsedInputs,
      ...(kind === 'SCHEDULE'
        ? {
            scheduleType,
            cron: scheduleType === 'CRON' ? cron : null,
            runAt: scheduleType === 'ONCE' && runAt ? new Date(runAt).toISOString() : null,
            timeZone,
            excludedDates: excluded,
            misfirePolicy: misfire,
          }
        : { sourceAutomationId: source, sourceStatuses: statuses, upstreamArgument: upstream || null }),
    })

  return (
    <Stack>
      <SegmentedControl
        value={kind}
        onChange={(v) => setKind(v as 'SCHEDULE' | 'COMPLETION')}
        data={[
          { value: 'SCHEDULE', label: 'Schedule' },
          { value: 'COMPLETION', label: 'After another automation' },
        ]}
      />
      <TextInput label="Name" required value={name} onChange={(e) => setName(e.currentTarget.value)} maxLength={100} />
      <Group grow align="flex-start">
        <Select
          label="Version"
          required
          data={(versions.data ?? [])
            .filter((v) => v.status === 'PUBLISHED' && v.definitionHash)
            .map((v) => ({ value: String(v.versionNumber), label: `v${v.versionNumber}` }))}
          value={versionNumber}
          onChange={setVersionNumber}
        />
        <Select
          label="Environment"
          placeholder="Default configuration"
          clearable
          data={(environments.data ?? []).map((e) => ({ value: e.id, label: e.name }))}
          value={environmentId}
          onChange={setEnvironmentId}
        />
      </Group>
      {kind === 'SCHEDULE' ? (
        <>
          <SegmentedControl
            value={scheduleType}
            onChange={(v) => setScheduleType(v as 'CRON' | 'ONCE')}
            data={[
              { value: 'CRON', label: 'Repeating (cron)' },
              { value: 'ONCE', label: 'Once' },
            ]}
          />
          <Group grow align="flex-start">
            {scheduleType === 'CRON' ? (
              <TextInput
                label="Cron expression"
                description="minute hour day-of-month month day-of-week"
                value={cron}
                onChange={(e) => setCron(e.currentTarget.value)}
                error={preview.error ? 'Invalid expression' : undefined}
              />
            ) : (
              <TextInput label="Run at" type="datetime-local" value={runAt} onChange={(e) => setRunAt(e.currentTarget.value)} />
            )}
            <Select label="Time zone" searchable data={ZONES} value={timeZone} onChange={(v) => setTimeZone(v ?? 'UTC')} />
          </Group>
          {scheduleType === 'CRON' && preview.data && (
            <Text size="xs" c="dimmed">
              Next: {preview.data.slice(0, 3).map((t) => formatDateTime(t)).join(' · ')}
            </Text>
          )}
          <Group grow align="flex-start">
            <TagsInput
              label="Excluded dates"
              description="YYYY-MM-DD in the schedule's time zone (holidays)"
              value={excluded}
              onChange={setExcluded}
            />
            <Select
              label="If the engine was down"
              data={[
                { value: 'SKIP', label: 'Skip missed fires' },
                { value: 'RUN_ONCE', label: 'Run once when back' },
              ]}
              value={misfire}
              onChange={(v) => setMisfire((v as 'SKIP' | 'RUN_ONCE') ?? 'SKIP')}
            />
          </Group>
        </>
      ) : (
        <>
          <Select
            label="When this automation ends"
            required
            searchable
            data={(automations.data?.items ?? []).map((a) => ({ value: a.id, label: a.name }))}
            value={source}
            onChange={setSource}
          />
          <Group grow align="flex-start">
            <MultiSelect label="With status" data={END_STATUSES} value={statuses} onChange={setStatuses} />
            <TextInput
              label="Pass the upstream result as"
              description="Optional OBJECT input argument"
              value={upstream}
              onChange={(e) => setUpstream(e.currentTarget.value)}
            />
          </Group>
        </>
      )}
      <JsonInput label="Inputs" value={inputs} onChange={setInputs} autosize minRows={3} formatOnBlur error={parsedInputs ? null : 'Must be a JSON object'} />
      <Text size="xs" c="dimmed">
        The trigger runs with your authority. If you later lose permission to run this automation, its fires fail and are recorded.
      </Text>
      <Group justify="flex-end">
        <Button variant="default" onClick={onCancel}>
          Cancel
        </Button>
        <Button
          loading={submitting}
          disabled={!name.trim() || !versionNumber || !parsedInputs || (kind === 'COMPLETION' && (!source || statuses.length === 0))}
          onClick={submit}
        >
          Create trigger
        </Button>
      </Group>
    </Stack>
  )
}

/** Schedules and completion triggers of one automation. */
export function TriggersPanel({ tenantId, automationId, canManage }: { tenantId: string; automationId: string; canManage: boolean }) {
  const api = useApi()
  const [creating, setCreating] = useState(false)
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
  const toggle = useActionMutation({
    action: (t: Trigger) => api.post<Trigger>(tenantApi(tenantId, `/triggers/${t.id}/${t.enabled ? 'disable' : 'enable'}`)),
    invalidate: [key],
    successMessage: (t) => `${t.name} ${t.enabled ? 'enabled' : 'disabled'}`,
  })

  return (
    <div>
      <Group justify="space-between" mb="sm">
        <Title order={4}>Schedules and triggers</Title>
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
            <Table striped>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Name</Table.Th>
                  <Table.Th>When</Table.Th>
                  <Table.Th>Version</Table.Th>
                  <Table.Th>Next fire</Table.Th>
                  <Table.Th>Enabled</Table.Th>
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
                      <Switch checked={t.enabled} disabled={!canManage || toggle.isPending} onChange={() => toggle.mutate(t)} />
                    </Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          )
        }
      </QueryState>
      <Modal opened={creating} onClose={() => setCreating(false)} title="Add trigger" size="xl">
        <TriggerForm
          tenantId={tenantId}
          automationId={automationId}
          submitting={create.isPending}
          onCancel={() => setCreating(false)}
          onSubmit={(body) => create.mutate(body)}
        />
      </Modal>
      <Drawer opened={!!history} onClose={() => setHistory(null)} position="right" size="lg" title={history ? `${history.name} — history` : ''}>
        <QueryState query={events}>
          {(list) =>
            list.length === 0 ? (
              <EmptyState>No events yet.</EmptyState>
            ) : (
              <Table striped>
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
              </Table>
            )
          }
        </QueryState>
      </Drawer>
    </div>
  )
}
