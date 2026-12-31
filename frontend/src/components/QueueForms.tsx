import { Button, Group, JsonInput, NumberInput, Select, Stack, Text, TextInput, Textarea } from '@mantine/core'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { useApi } from '../api/client'
import { Row } from './common'
import { tenantApi } from '../api/hooks'
import type { Automation, Environment, Page } from '../api/types'
import { parseInput } from '../studio/model'
import type { Argument } from '../studio/types'
import { InputField } from './InputFields'
import { needed, useVersions } from './inputs'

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
  const { usable, none, versionNumber, args } = useVersions(tenantId, v.automationId, v.versionNumber)
  const inputs = (args ?? []).filter((a) => a.direction === 'IN')
  const required = inputs.filter(needed)
  // One that fits is suggested: the only one, or the only one that has to be filled.
  const suggested = inputs.length === 1 ? inputs[0] : required.length === 1 ? required[0] : undefined
  const itemArgument = inputs.find((a) => a.name === v.itemArgument)?.name ?? suggested?.name ?? null
  const unfilled = required.filter((a) => a.name !== itemArgument)
  const environments = useQuery({
    queryKey: ['tenant', tenantId, 'environments'],
    queryFn: () => api.get<Environment[]>(tenantApi(tenantId, '/environments')),
  })
  const num = (x: number | string) => (typeof x === 'number' ? x : Number(x) || 0)
  return (
    <Stack>
      <TextInput label="Name" required value={v.name} onChange={(e) => set('name', e.currentTarget.value)} maxLength={100} />
      <Textarea label="Description" value={v.description} onChange={(e) => set('description', e.currentTarget.value)} />
      <Row>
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
          data={usable.map((x) => ({ value: String(x.versionNumber), label: `v${x.versionNumber}` }))}
          value={versionNumber && String(versionNumber)}
          onChange={(n) => set('versionNumber', Number(n))}
          allowDeselect={false}
          error={none ? 'Publish a version of it in the Studio first.' : undefined}
        />
      </Row>
      <Row>
        <Select
          label="Environment"
          placeholder="Default configuration"
          clearable
          data={(environments.data ?? []).map((e) => ({ value: e.id, label: e.name }))}
          value={v.environmentId}
          onChange={(id) => set('environmentId', id)}
        />
        <Select
          label="Input for the item"
          description="This input of the automation gets the data of each item"
          inputWrapperOrder={['label', 'input', 'description', 'error']}
          required
          data={inputs.map((a) => a.name)}
          value={itemArgument}
          onChange={(name) => set('itemArgument', name ?? '')}
          allowDeselect={false}
          error={
            args && inputs.length === 0
              ? 'This automation has no input that could take an item.'
              : required.length > 1
                ? `This automation needs ${required.map((a) => a.name).join(' and ')}. A queue can fill only one input.`
                : itemArgument && unfilled.length > 0
                  ? `This automation also needs ${unfilled[0].name}.`
                  : undefined
          }
        />
      </Row>
      <Row onPhones={2}>
        <NumberInput label="Max concurrency" min={1} max={100} value={v.maxConcurrency} onChange={(x) => set('maxConcurrency', num(x))} />
        <NumberInput label="Max attempts" min={1} max={20} value={v.maxAttempts} onChange={(x) => set('maxAttempts', num(x))} />
        <NumberInput label="First retry after (s)" min={0} max={86400} value={v.retryInitialSeconds} onChange={(x) => set('retryInitialSeconds', num(x))} />
        <NumberInput label="Backoff factor" min={1} max={10} step={0.5} decimalScale={2} value={v.retryBackoff} onChange={(x) => set('retryBackoff', num(x))} />
      </Row>
      <Text size="xs" c="dimmed">
        A failed item is tried again, each time after a longer wait. When its attempts are used up, it is set aside as a dead letter.
        Errors whose code starts with "Business" and wrong inputs are not tried again.
      </Text>
      <Group justify="flex-end">
        <Button variant="default" onClick={onCancel}>
          Cancel
        </Button>
        <Button loading={submitting} disabled={!v.name.trim() || !args || !itemArgument || unfilled.length > 0} onClick={() => onSubmit({ ...v, versionNumber, itemArgument: itemArgument! })}>
          Save
        </Button>
      </Group>
    </Stack>
  )
}

export function AddItemForm({
  argument,
  submitting,
  onSubmit,
  onCancel,
}: {
  /** The input that gets the item, once it is known. */
  argument: Argument | undefined
  submitting: boolean
  onSubmit: (values: { reference: string; payload: unknown; priority: number }) => void
  onCancel: () => void
}) {
  const [reference, setReference] = useState('')
  const [payload, setPayload] = useState('{\n  \n}')
  const [text, setText] = useState('')
  const [priority, setPriority] = useState<number | string>(50)
  // A plain value is typed as it is; everything else is written as JSON.
  const plain = argument && ['STRING', 'INTEGER', 'NUMBER', 'BOOLEAN'].includes(argument.type)
  const { value: parsed, error } = plain ? parseInput(text, argument) : parseInput(payload, argument ?? { type: 'ANY' })
  return (
    <Stack>
      <TextInput
        label="Reference"
        description="Optional business key, for example an invoice number. A reference can be added to a queue only once."
        value={reference}
        onChange={(e) => setReference(e.currentTarget.value)}
        maxLength={200}
      />
      {plain ? (
        <InputField argument={{ ...argument, required: true, defaultValue: undefined }} text={text} onChange={setText} error={error} />
      ) : (
        <JsonInput
          label="Data of the item"
          description={'As JSON, for example {"supplier": "Acme", "amount": 250}'}
          value={payload}
          onChange={setPayload}
          autosize
          minRows={4}
          error={error}
        />
      )}
      <NumberInput label="Priority" min={0} max={100} value={priority} onChange={setPriority} />
      <Group justify="flex-end">
        <Button variant="default" onClick={onCancel}>
          Cancel
        </Button>
        <Button
          loading={submitting}
          disabled={parsed === undefined}
          onClick={() => onSubmit({ reference, payload: parsed, priority: typeof priority === 'number' ? priority : 50 })}
        >
          Add item
        </Button>
      </Group>
    </Stack>
  )
}
