import { Button, Group, JsonInput, NumberInput, Select, Stack, Text, TextInput, Textarea } from '@mantine/core'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { useApi } from '../api/client'
import { tenantApi } from '../api/hooks'
import type { Automation, AutomationVersion, Environment, Page } from '../api/types'

export type QueueFormValues = {
  name: string
  description: string
  automationId: string | null
  versionNumber: number | null
  environmentId: string | null
  itemArgument: string
  maxConcurrency: number
  maxAttempts: number
  retryInitialSeconds: number
  retryBackoff: number
}

// eslint-disable-next-line react-refresh/only-export-components
export const emptyQueue: QueueFormValues = {
  name: '',
  description: '',
  automationId: null,
  versionNumber: null,
  environmentId: null,
  itemArgument: 'item',
  maxConcurrency: 1,
  maxAttempts: 3,
  retryInitialSeconds: 30,
  retryBackoff: 2,
}

export function QueueForm({
  tenantId,
  initial,
  submitting,
  onSubmit,
  onCancel,
}: {
  tenantId: string
  initial: QueueFormValues
  submitting: boolean
  onSubmit: (values: QueueFormValues) => void
  onCancel: () => void
}) {
  const api = useApi()
  const [v, setV] = useState(initial)
  const set = <K extends keyof QueueFormValues>(key: K, value: QueueFormValues[K]) => setV((old) => ({ ...old, [key]: value }))
  const automations = useQuery({
    queryKey: ['tenant', tenantId, 'automations', 'all'],
    queryFn: () => api.get<Page<Automation>>(tenantApi(tenantId, '/automations?size=200')),
  })
  const versions = useQuery({
    queryKey: ['tenant', tenantId, 'automations', v.automationId, 'versions'],
    queryFn: () => api.get<AutomationVersion[]>(tenantApi(tenantId, `/automations/${v.automationId}/versions`)),
    enabled: !!v.automationId,
  })
  const environments = useQuery({
    queryKey: ['tenant', tenantId, 'environments'],
    queryFn: () => api.get<Environment[]>(tenantApi(tenantId, '/environments')),
  })
  const num = (x: number | string) => (typeof x === 'number' ? x : Number(x) || 0)
  return (
    <Stack>
      <TextInput label="Name" required value={v.name} onChange={(e) => set('name', e.currentTarget.value)} maxLength={100} />
      <Textarea label="Description" value={v.description} onChange={(e) => set('description', e.currentTarget.value)} />
      <Group grow align="flex-start">
        <Select
          label="Automation"
          required
          searchable
          data={(automations.data?.items ?? []).filter((a) => a.status === 'ACTIVE').map((a) => ({ value: a.id, label: a.name }))}
          value={v.automationId}
          onChange={(id) => setV((old) => ({ ...old, automationId: id, versionNumber: null }))}
        />
        <Select
          label="Version"
          required
          data={(versions.data ?? [])
            .filter((x) => x.status === 'PUBLISHED' && x.definitionHash)
            .map((x) => ({ value: String(x.versionNumber), label: `v${x.versionNumber}` }))}
          value={v.versionNumber ? String(v.versionNumber) : null}
          onChange={(n) => set('versionNumber', n ? Number(n) : null)}
        />
      </Group>
      <Group grow align="flex-start">
        <Select
          label="Environment"
          placeholder="Default configuration"
          clearable
          data={(environments.data ?? []).map((e) => ({ value: e.id, label: e.name }))}
          value={v.environmentId}
          onChange={(id) => set('environmentId', id)}
        />
        <TextInput
          label="Item argument"
          description="The workflow input that receives each item's payload"
          required
          value={v.itemArgument}
          onChange={(e) => set('itemArgument', e.currentTarget.value)}
        />
      </Group>
      <Group grow align="flex-start">
        <NumberInput label="Max concurrency" min={1} max={100} value={v.maxConcurrency} onChange={(x) => set('maxConcurrency', num(x))} />
        <NumberInput label="Max attempts" min={1} max={20} value={v.maxAttempts} onChange={(x) => set('maxAttempts', num(x))} />
        <NumberInput label="First retry after (s)" min={0} max={86400} value={v.retryInitialSeconds} onChange={(x) => set('retryInitialSeconds', num(x))} />
        <NumberInput label="Backoff factor" min={1} max={10} step={0.5} decimalScale={2} value={v.retryBackoff} onChange={(x) => set('retryBackoff', num(x))} />
      </Group>
      <Text size="xs" c="dimmed">
        Failed items are retried with exponential backoff until the attempts run out, then dead-lettered. Errors whose code starts with
        "Business" and validation failures are not retried.
      </Text>
      <Group justify="flex-end">
        <Button variant="default" onClick={onCancel}>
          Cancel
        </Button>
        <Button loading={submitting} disabled={!v.name.trim() || !v.automationId || !v.versionNumber} onClick={() => onSubmit(v)}>
          Save
        </Button>
      </Group>
    </Stack>
  )
}

export function AddItemForm({
  submitting,
  onSubmit,
  onCancel,
}: {
  submitting: boolean
  onSubmit: (values: { reference: string; payload: unknown; priority: number }) => void
  onCancel: () => void
}) {
  const [reference, setReference] = useState('')
  const [payload, setPayload] = useState('{\n  \n}')
  const [priority, setPriority] = useState<number | string>(50)
  let parsed: unknown = undefined
  let error: string | null = null
  try {
    parsed = JSON.parse(payload)
  } catch {
    error = 'Not valid JSON'
  }
  return (
    <Stack>
      <TextInput
        label="Reference"
        description="Optional business key, for example an invoice number. A reference can be added to a queue only once."
        value={reference}
        onChange={(e) => setReference(e.currentTarget.value)}
        maxLength={200}
      />
      <JsonInput label="Payload" value={payload} onChange={setPayload} autosize minRows={4} formatOnBlur error={error} />
      <NumberInput label="Priority" min={0} max={100} value={priority} onChange={setPriority} />
      <Group justify="flex-end">
        <Button variant="default" onClick={onCancel}>
          Cancel
        </Button>
        <Button
          loading={submitting}
          disabled={!!error}
          onClick={() => onSubmit({ reference, payload: parsed, priority: typeof priority === 'number' ? priority : 50 })}
        >
          Add item
        </Button>
      </Group>
    </Stack>
  )
}
