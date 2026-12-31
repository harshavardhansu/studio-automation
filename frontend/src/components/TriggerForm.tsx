import { Button, Group, MultiSelect, NumberInput, Pill, SegmentedControl, Select, Stack, Text, TextInput } from '@mantine/core'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { errorMessage, useApi } from '../api/client'
import { Row } from './common'
import { tenantApi } from '../api/hooks'
import type { Automation, Environment, Page, Trigger } from '../api/types'
import { formatDateTime } from './helpers'
import { InputFields } from './InputFields'
import { useInputs, useVersions } from './inputs'
import { cronOf, EVERY, MONTH_DAYS, rhythmOf, WEEKDAYS, type Rhythm } from './schedule'

const END_STATUSES = ['SUCCEEDED', 'FAILED', 'CANCELLED', 'TIMED_OUT', 'NEEDS_REVIEW']
const ZONES = typeof Intl.supportedValuesOf === 'function' ? Intl.supportedValuesOf('timeZone') : ['UTC']
const OWN_ZONE = Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC'

/** A time as the browser's date field wants it: on the clock of the person who looks at it. */
function onOwnClock(time: string | null | undefined): string {
  if (!time) return ''
  const at = new Date(time)
  return new Date(at.getTime() - at.getTimezoneOffset() * 60_000).toISOString().slice(0, 16)
}

/** Creates a trigger, or changes one. */
export function TriggerForm({
  tenantId,
  automationId,
  initial,
  submitting,
  onSubmit,
  onCancel,
}: {
  tenantId: string
  automationId: string
  initial: Trigger | null
  submitting: boolean
  onSubmit: (body: Record<string, unknown>) => void
  onCancel: () => void
}) {
  const api = useApi()
  const [kind, setKind] = useState(initial?.kind ?? 'SCHEDULE')
  const [scheduleType, setScheduleType] = useState(initial?.scheduleType ?? 'CRON')
  const [name, setName] = useState(initial?.name ?? '')
  const [chosenVersion, setChosenVersion] = useState(initial?.versionNumber ?? null)
  const [environmentId, setEnvironmentId] = useState<string | null>(initial?.environmentId ?? null)
  const [rhythm, setRhythm] = useState<Rhythm>(() => rhythmOf(initial?.cron ?? '0 9 * * 1-5'))
  const [timeZone, setTimeZone] = useState(initial?.timeZone ?? OWN_ZONE)
  const [runAt, setRunAt] = useState(() => onOwnClock(initial?.runAt))
  const [excluded, setExcluded] = useState(initial?.excludedDates ?? [])
  const [holiday, setHoliday] = useState('')
  const [misfire, setMisfire] = useState(initial?.misfirePolicy ?? 'SKIP')
  const [source, setSource] = useState(initial?.sourceAutomationId ?? null)
  const [statuses, setStatuses] = useState(initial?.kind === 'COMPLETION' ? initial.sourceStatuses : ['SUCCEEDED'])
  const [resultInto, setResultInto] = useState(initial?.upstreamArgument ?? null)
  const cron = cronOf(rhythm)
  const repeating = kind === 'SCHEDULE' && scheduleType === 'CRON'

  const { usable, none, versionNumber, args } = useVersions(tenantId, automationId, chosenVersion)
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
    enabled: repeating && cron !== '',
    retry: false,
  })
  // The server writes them in the schedule's time zone, so they begin with its day.
  const next = (preview.data ?? []).filter((t) => !excluded.includes(t.slice(0, 10))).slice(0, 3)
  const inputs = useInputs(args ?? [], kind === 'COMPLETION' ? resultInto : null, initial?.inputs)

  const ready =
    name.trim() !== '' &&
    args &&
    !inputs.wrong &&
    (kind === 'COMPLETION' ? source && statuses.length > 0 : repeating ? cron !== '' && !preview.error : runAt !== '')
  const submit = () => {
    const collected = inputs.collect()
    if (!collected) return
    onSubmit({
      name,
      automationId,
      versionNumber,
      environmentId,
      kind,
      inputs: collected,
      ...(kind === 'SCHEDULE'
        ? {
            scheduleType,
            cron: repeating ? cron : null,
            runAt: repeating ? null : new Date(runAt).toISOString(),
            timeZone: repeating ? timeZone : OWN_ZONE,
            startAt: initial?.startAt ?? null,
            endAt: initial?.endAt ?? null,
            excludedDates: repeating ? excluded : [],
            misfirePolicy: misfire,
          }
        : { sourceAutomationId: source, sourceStatuses: statuses, upstreamArgument: resultInto }),
    })
  }
  const change = (part: Partial<Rhythm>) => setRhythm((r) => ({ ...r, ...part }))

  return (
    <Stack>
      {!initial && (
        <SegmentedControl
          value={kind}
          onChange={(v) => setKind(v as Trigger['kind'])}
          data={[
            { value: 'SCHEDULE', label: 'Schedule' },
            { value: 'COMPLETION', label: 'After another automation' },
          ]}
        />
      )}
      <TextInput label="Name" required value={name} onChange={(e) => setName(e.currentTarget.value)} maxLength={100} data-autofocus />
      <Row>
        <Select
          label="Version"
          required
          data={usable.map((v) => ({ value: String(v.versionNumber), label: `v${v.versionNumber}` }))}
          value={versionNumber && String(versionNumber)}
          onChange={(v) => setChosenVersion(Number(v))}
          allowDeselect={false}
          error={none ? 'Publish a version in the Studio first.' : undefined}
        />
        <Select
          label="Environment"
          placeholder="Default configuration"
          clearable
          data={(environments.data ?? []).map((e) => ({ value: e.id, label: e.name }))}
          value={environmentId}
          onChange={setEnvironmentId}
        />
      </Row>
      {kind === 'SCHEDULE' ? (
        <>
          <SegmentedControl
            value={scheduleType}
            onChange={(v) => setScheduleType(v as 'CRON' | 'ONCE')}
            data={[
              { value: 'CRON', label: 'Repeating' },
              { value: 'ONCE', label: 'Once' },
            ]}
          />
          {repeating ? (
            <>
              <Row>
                <Select
                  label="How often"
                  data={EVERY}
                  value={rhythm.every}
                  onChange={(v) => change({ every: v as Rhythm['every'], ...(v === 'OTHER' ? { cron } : {}) })}
                  allowDeselect={false}
                />
                {rhythm.every === 'WEEK' && <Select label="On" data={WEEKDAYS} value={rhythm.weekday} onChange={(v) => change({ weekday: v ?? '1' })} allowDeselect={false} />}
                {rhythm.every === 'MONTH' && (
                  <Select
                    label="On day"
                    data={MONTH_DAYS}
                    value={rhythm.day}
                    onChange={(v) => change({ day: v ?? '1' })}
                    allowDeselect={false}
                    description={Number(rhythm.day) > 28 ? 'Shorter months are left out.' : undefined}
                    inputWrapperOrder={['label', 'input', 'description', 'error']}
                  />
                )}
                {rhythm.every === 'HOUR' ? (
                  <NumberInput label="At minute" min={0} max={59} allowDecimal={false} value={Number(rhythm.time.slice(3))} onChange={(v) => change({ time: `00:${String(Number(v) || 0).padStart(2, '0')}` })} />
                ) : rhythm.every === 'OTHER' ? (
                  <TextInput
                    label="Cron pattern"
                    description="Minute, hour, day of the month, month, weekday"
                    value={rhythm.cron}
                    onChange={(e) => change({ cron: e.currentTarget.value })}
                    error={preview.error ? errorMessage(preview.error) : undefined}
                  />
                ) : (
                  <TextInput label="At" type="time" required value={rhythm.time} onChange={(e) => change({ time: e.currentTarget.value })} />
                )}
              </Row>
              <Select label="Time zone" searchable data={ZONES.includes(timeZone) ? ZONES : [timeZone, ...ZONES]} value={timeZone} onChange={(v) => setTimeZone(v ?? 'UTC')} allowDeselect={false} />
              {/* The line stays while it is worked out again: otherwise the fields below would move, and a click would miss. */}
              <Text size="xs" c="dimmed">
                {next.length > 0 ? `Next${timeZone === OWN_ZONE ? '' : ' (on your clock)'}: ${next.map((t) => formatDateTime(t)).join(' · ')}` : '\u00a0'}
              </Text>
              <Stack gap={6}>
                <Group align="flex-end" gap="xs">
                  <TextInput label="Not on these days" description="For example public holidays" type="date" value={holiday} onChange={(e) => setHoliday(e.currentTarget.value)} />
                  <Button
                    variant="default"
                    disabled={holiday === ''}
                    onClick={() => {
                      setExcluded((all) => [...new Set([...all, holiday])].sort())
                      setHoliday('')
                    }}
                  >
                    Add day
                  </Button>
                </Group>
                {excluded.length > 0 && (
                  <Pill.Group>
                    {excluded.map((day) => (
                      <Pill key={day} withRemoveButton onRemove={() => setExcluded((all) => all.filter((d) => d !== day))} removeButtonProps={{ 'aria-label': `Remove ${day}`, 'aria-hidden': false, tabIndex: 0 }}>
                        {new Date(`${day}T00:00`).toLocaleDateString()}
                      </Pill>
                    ))}
                  </Pill.Group>
                )}
              </Stack>
            </>
          ) : (
            <TextInput label="Run at" description={`On your clock (${OWN_ZONE})`} type="datetime-local" required value={runAt} onChange={(e) => setRunAt(e.currentTarget.value)} />
          )}
          <Select
            label="If the platform was not running at that time"
            data={[
              { value: 'SKIP', label: 'Leave out what was missed' },
              { value: 'RUN_ONCE', label: 'Run once when it is back' },
            ]}
            value={misfire}
            onChange={(v) => setMisfire((v as Trigger['misfirePolicy']) ?? 'SKIP')}
            allowDeselect={false}
          />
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
          <Row>
            <MultiSelect label="With status" data={END_STATUSES} value={statuses} onChange={setStatuses} />
            <Select
              label="Pass its result to the input"
              placeholder="To none"
              data={(args ?? []).filter((a) => a.direction === 'IN' && (a.type === 'OBJECT' || a.type === 'ANY')).map((a) => a.name)}
              nothingFoundMessage="Only an input of the type OBJECT can take it."
              value={resultInto}
              onChange={setResultInto}
              clearable
            />
          </Row>
        </>
      )}
      {args && <InputFields state={inputs} />}
      <Text size="xs" c="dimmed">
        The trigger runs with your authority. If you later lose permission to run this automation, its runs fail and are recorded.
      </Text>
      <Group justify="flex-end">
        <Button variant="default" onClick={onCancel}>
          Cancel
        </Button>
        <Button loading={submitting} disabled={!ready} onClick={submit}>
          {initial ? 'Save' : 'Create trigger'}
        </Button>
      </Group>
    </Stack>
  )
}
