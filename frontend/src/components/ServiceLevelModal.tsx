import { Button, Checkbox, Chip, Group, Modal, NumberInput, Select, Stack, Text, TextInput } from '@mantine/core'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { useApi } from '../api/client'
import { tenantApi } from '../api/hooks'
import type { ServiceLevel, ServiceLevelInput } from '../api/operations'
import type { Automation, Environment, Page } from '../api/types'
import { useActionMutation } from './helpers'

const DAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
const ZONES = typeof Intl.supportedValuesOf === 'function' ? Intl.supportedValuesOf('timeZone') : ['UTC']

/** What is promised for an automation. */
export function ServiceLevelModal({ tenantId, level, onClose }: { tenantId: string; level: ServiceLevel | null; onClose: () => void }) {
  const api = useApi()
  const [values, setValues] = useState<ServiceLevelInput>(
    level ?? { automationId: '', environmentId: null, maxMinutes: 60, targetPercent: 95, dueTime: null, dueWeekdays: [], timeZone: Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC' },
  )
  const change = (changes: Partial<ServiceLevelInput>) => setValues((v) => ({ ...v, ...changes }))
  const automations = useQuery({
    queryKey: ['tenant', tenantId, 'automations', 'all'],
    queryFn: () => api.get<Page<Automation>>(tenantApi(tenantId, '/automations?size=200&status=ACTIVE')),
  })
  const environments = useQuery({ queryKey: ['tenant', tenantId, 'environments'], queryFn: () => api.get<Environment[]>(tenantApi(tenantId, '/environments')) })
  const invalidate = [['tenant', tenantId, 'service-levels']]
  const save = useActionMutation({
    action: () => {
      const { automationId, environmentId, maxMinutes, targetPercent, dueTime, dueWeekdays, timeZone } = values
      const body = { automationId, environmentId, maxMinutes, targetPercent, dueTime, dueWeekdays, timeZone }
      return level
        ? api.put<ServiceLevel>(tenantApi(tenantId, `/service-levels/${level.id}`), { level: body, version: level.version })
        : api.post<ServiceLevel>(tenantApi(tenantId, '/service-levels'), body)
    },
    invalidate,
    successMessage: 'Service level saved',
    onSuccess: onClose,
  })
  const remove = useActionMutation({
    action: () => api.del(tenantApi(tenantId, `/service-levels/${level?.id}`)),
    invalidate,
    successMessage: 'Service level deleted',
    onSuccess: onClose,
  })
  const complete = values.automationId && values.maxMinutes > 0 && values.targetPercent > 0 && (values.dueTime === null || (values.dueTime && values.dueWeekdays.length > 0))
  return (
    <Modal opened onClose={onClose} title={level ? 'Change service level' : 'New service level'} size="lg">
      <Stack>
        <Group grow align="flex-start">
          <Select label="Automation" data={(automations.data?.items ?? []).map((a) => ({ value: a.id, label: a.name }))} value={values.automationId || null} onChange={(id) => id && change({ automationId: id })} searchable required />
          <Select
            label="Environment"
            placeholder="Every environment"
            data={(environments.data ?? []).map((e) => ({ value: e.id, label: e.name }))}
            value={values.environmentId}
            onChange={(environmentId) => change({ environmentId })}
            clearable
          />
        </Group>
        <Group grow align="flex-start">
          <NumberInput label="Done within (minutes)" description="From the request to the successful end" min={1} max={43200} value={values.maxMinutes} onChange={(v) => change({ maxMinutes: Number(v) || 0 })} />
          <NumberInput label="For how many percent" description="Of all executions that were not cancelled" min={1} max={100} value={values.targetPercent} onChange={(v) => change({ targetPercent: Number(v) || 0 })} />
        </Group>
        <Checkbox
          label="It also has to be done until a certain time of day"
          checked={values.dueTime !== null}
          onChange={(e) => change(e.currentTarget.checked ? { dueTime: '06:00', dueWeekdays: [1, 2, 3, 4, 5] } : { dueTime: null, dueWeekdays: [] })}
        />
        {values.dueTime !== null && (
          <Stack gap="xs" pl="lg">
            <Group align="flex-end">
              <TextInput type="time" label="Until" value={values.dueTime.slice(0, 5)} onChange={(e) => change({ dueTime: e.currentTarget.value })} />
              <Select label="Time zone" data={ZONES} value={values.timeZone} onChange={(z) => z && change({ timeZone: z })} searchable allowDeselect={false} />
            </Group>
            <Chip.Group multiple value={values.dueWeekdays.map(String)} onChange={(days) => change({ dueWeekdays: days.map(Number).sort() })}>
              <Group gap={6}>
                {DAYS.map((name, i) => (
                  <Chip key={name} value={String(i + 1)} size="xs">
                    {name}
                  </Chip>
                ))}
              </Group>
            </Chip.Group>
            <Text size="xs" c="dimmed">
              One execution has to succeed between the deadline before and this one.
            </Text>
          </Stack>
        )}
        <Group justify="space-between">
          {level ? (
            <Button color="red" variant="subtle" loading={remove.isPending} onClick={() => remove.mutate(undefined)}>
              Delete
            </Button>
          ) : (
            <span />
          )}
          <Group>
            <Button variant="default" onClick={onClose}>
              Cancel
            </Button>
            <Button disabled={!complete} loading={save.isPending} onClick={() => save.mutate(undefined)}>
              Save
            </Button>
          </Group>
        </Group>
      </Stack>
    </Modal>
  )
}
