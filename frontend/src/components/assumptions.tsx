import { Button, Group, Modal, NumberInput, SegmentedControl, Stack, Text, TextInput, Textarea } from '@mantine/core'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { useApi } from '../api/client'
import { tenantApi } from '../api/hooks'
import type { BusinessCase, BusinessCaseView, Rates } from '../api/insights'
import { QueryState } from './common'
import { useActionMutation } from './helpers'

const amount = (v: number | string): number | null => (v === '' ? null : Number(v))

/** What an hour of a worker and a month of the platform cost. */
export function RatesModal({ tenantId, rates, onClose }: { tenantId: string; rates: Rates | null; onClose: () => void }) {
  const api = useApi()
  const [values, setValues] = useState<Rates>(rates ?? { currency: 'EUR', workerHour: null, platformMonth: null, source: '', version: 0 })
  const save = useActionMutation({
    action: () => api.put<Rates>(tenantApi(tenantId, '/insights/rates'), { currency: values.currency, workerHour: values.workerHour, platformMonth: values.platformMonth, source: values.source, version: values.version }),
    invalidate: [['tenant', tenantId, 'insights']],
    successMessage: 'Rates saved',
    onSuccess: onClose,
  })
  return (
    <Modal opened onClose={onClose} title="Cost rates">
      <Stack>
        <TextInput label="Currency" description="Three letters. The prices in connections to AI models have to be in it too." value={values.currency} maxLength={3} onChange={(e) => setValues({ ...values, currency: e.currentTarget.value.toUpperCase() })} />
        <NumberInput label="One hour of a worker" description="Machine, licences, care, divided by the hours" min={0} value={values.workerHour ?? ''} onChange={(v) => setValues({ ...values, workerHour: amount(v) })} />
        <NumberInput label="The platform per month" description="Servers, database, operation. Shared out by the number of executions." min={0} value={values.platformMonth ?? ''} onChange={(v) => setValues({ ...values, platformMonth: amount(v) })} />
        <Textarea label="Where do these numbers come from?" required value={values.source} maxLength={1000} onChange={(e) => setValues({ ...values, source: e.currentTarget.value })} />
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button disabled={!/^[A-Z]{3}$/.test(values.currency) || !values.source.trim()} loading={save.isPending} onClick={() => save.mutate(undefined)}>
            Save
          </Button>
        </Group>
      </Stack>
    </Modal>
  )
}

/** What a success of an automation saves, according to somebody. */
export function BusinessCaseModal({ tenantId, automationId, name, onClose }: { tenantId: string; automationId: string; name: string; onClose: () => void }) {
  const api = useApi()
  const cases = useQuery({ queryKey: ['tenant', tenantId, 'insights', 'cases'], queryFn: () => api.get<BusinessCaseView[]>(tenantApi(tenantId, '/insights/business-cases')) })
  return (
    <Modal opened onClose={onClose} title={`What ${name} saves`}>
      <QueryState query={cases}>
        {(known) => <CaseForm tenantId={tenantId} automationId={automationId} known={known.find((c) => c.automationId === automationId) ?? null} onClose={onClose} />}
      </QueryState>
    </Modal>
  )
}

function CaseForm({ tenantId, automationId, known, onClose }: { tenantId: string; automationId: string; known: BusinessCaseView | null; onClose: () => void }) {
  const api = useApi()
  const [values, setValues] = useState<BusinessCase>(known ?? { unit: 'EXECUTION', minutesPerUnit: 0, personHour: 0, buildCost: 0, monthCost: 0, source: '', version: 0 })
  const path = tenantApi(tenantId, `/automations/${automationId}/business-case`)
  const invalidate = [['tenant', tenantId, 'insights']]
  const save = useActionMutation({
    action: () => {
      const { unit, minutesPerUnit, personHour, buildCost, monthCost, source, version } = values
      return api.put<BusinessCaseView>(path, { unit, minutesPerUnit, personHour, buildCost, monthCost, source, version })
    },
    invalidate,
    successMessage: 'Assumption saved',
    onSuccess: onClose,
  })
  const remove = useActionMutation({ action: () => api.del(path), invalidate, successMessage: 'Assumption deleted', onSuccess: onClose })
  const field = (key: 'minutesPerUnit' | 'personHour' | 'buildCost' | 'monthCost', label: string, description?: string) => (
    <NumberInput label={label} description={description} min={0} value={values[key]} onChange={(v) => setValues({ ...values, [key]: Number(v) || 0 })} />
  )
  return (
    <Stack>
      <Text size="sm" c="dimmed">
        This is an assumption, not a measurement. The page shows it as an estimate, with your name and your source.
      </Text>
      <SegmentedControl
        data={[
          { value: 'EXECUTION', label: 'Per successful execution' },
          { value: 'WORK_ITEM', label: 'Per finished queue item' },
        ]}
        value={values.unit}
        onChange={(unit) => setValues({ ...values, unit: unit as BusinessCase['unit'] })}
      />
      <Group grow>
        {field('minutesPerUnit', 'Minutes of work saved')}
        {field('personHour', 'Cost of a working hour')}
      </Group>
      <Group grow align="flex-start">
        {field('buildCost', 'Cost to build it', 'Once')}
        {field('monthCost', 'Further cost per month', 'Beyond the cost rates')}
      </Group>
      <Textarea label="Where do these numbers come from?" required value={values.source} maxLength={1000} onChange={(e) => setValues({ ...values, source: e.currentTarget.value })} />
      <Group justify="space-between">
        {known ? (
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
          <Button disabled={!values.source.trim() || !values.minutesPerUnit} loading={save.isPending} onClick={() => save.mutate(undefined)}>
            Save
          </Button>
        </Group>
      </Group>
    </Stack>
  )
}
