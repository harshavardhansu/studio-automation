import { Alert, Button, Group, JsonInput, Modal, NumberInput, Select, Stack, Text } from '@mantine/core'
import { useQuery } from '@tanstack/react-query'
import { useMemo, useRef, useState } from 'react'
import { useNavigate } from 'react-router'
import { useApi } from '../api/client'
import { tenantApi } from '../api/hooks'
import type { ExecutionPolicy } from '../api/governance'
import type { AutomationVersion, Environment, Execution } from '../api/types'
import { useActionMutation } from './helpers'

type Argument = { name: string; direction: 'IN' | 'OUT' | 'IN_OUT'; type: string; required: boolean; defaultValue?: string }
type VersionDetail = AutomationVersion & { definition: { arguments?: Argument[] } | null }

/** A starting value for each input argument, so the JSON editor shows what the workflow expects. */
function template(args: Argument[]): string {
  const example: Record<string, unknown> = {}
  for (const a of args.filter((x) => x.direction !== 'OUT')) {
    example[a.name] =
      a.type === 'INTEGER' || a.type === 'NUMBER' ? 0
      : a.type === 'BOOLEAN' ? false
      : a.type === 'LIST' ? []
      : a.type === 'OBJECT' ? {}
      : ''
  }
  return JSON.stringify(example, null, 2)
}

/** Starts an execution of a published version: version, environment, inputs and priority. */
export function RunExecutionModal({
  tenantId,
  automationId,
  automationName,
  opened,
  onClose,
}: {
  tenantId: string
  automationId: string
  automationName: string
  opened: boolean
  onClose: () => void
}) {
  const api = useApi()
  const navigate = useNavigate()
  const versions = useQuery({
    queryKey: ['tenant', tenantId, 'automations', automationId, 'versions'],
    queryFn: () => api.get<AutomationVersion[]>(tenantApi(tenantId, `/automations/${automationId}/versions`)),
    enabled: opened,
  })
  const environments = useQuery({
    queryKey: ['tenant', tenantId, 'environments'],
    queryFn: () => api.get<Environment[]>(tenantApi(tenantId, '/environments')),
    enabled: opened,
  })
  const policy = useQuery({
    queryKey: ['tenant', tenantId, 'execution-policy'],
    queryFn: () => api.get<ExecutionPolicy>(tenantApi(tenantId, '/execution-policy')),
    enabled: opened,
    retry: false,
  })
  const required = policy.data?.environmentRequired ?? false
  const runnable = useMemo(
    () => (versions.data ?? []).filter((v) => v.status === 'PUBLISHED' && v.definitionHash),
    [versions.data],
  )
  const [chosenVersionId, setVersionId] = useState<string | null>(null)
  const latest = runnable.length > 0 ? runnable.reduce((a, b) => (a.versionNumber > b.versionNumber ? a : b)).id : null
  const versionId = chosenVersionId ?? latest
  const [environmentId, setEnvironmentId] = useState<string | null>(null)
  const [editedInputs, setInputs] = useState<{ versionId: string | null; text: string } | null>(null)
  const [priority, setPriority] = useState<number | string>(50)
  // One key per attempt: a double click or a retried request starts one execution.
  const idempotencyKey = useRef(crypto.randomUUID())

  const version = useQuery({
    queryKey: ['tenant', tenantId, 'automations', automationId, 'versions', versionId],
    queryFn: () => api.get<VersionDetail>(tenantApi(tenantId, `/automations/${automationId}/versions/${versionId}`)),
    enabled: opened && !!versionId,
  })
  const args = version.data?.definition?.arguments ?? []
  const inputArgs = args.filter((a) => a.direction !== 'OUT')

  // The editor starts from the selected version's input template until the user edits it.
  const inputs =
    editedInputs && editedInputs.versionId === versionId ? editedInputs.text : template(version.data?.definition?.arguments ?? [])

  let parsed: Record<string, unknown> | null = null
  let parseError: string | null = null
  try {
    const value: unknown = JSON.parse(inputs || '{}')
    if (value === null || typeof value !== 'object' || Array.isArray(value)) parseError = 'Inputs must be a JSON object.'
    else parsed = value as Record<string, unknown>
  } catch {
    parseError = 'Inputs are not valid JSON.'
  }

  const start = useActionMutation({
    action: () =>
      api.postWithHeaders<Execution>(tenantApi(tenantId, '/executions'), {
        automationId,
        versionNumber: runnable.find((v) => v.id === versionId)?.versionNumber,
        environmentId,
        inputs: parsed,
        priority: typeof priority === 'number' ? priority : 50,
      }, { 'Idempotency-Key': idempotencyKey.current }),
    invalidate: [['tenant', tenantId, 'executions']],
    successMessage: (e) => (e.status === 'FAILED' ? 'Execution failed validation' : 'Execution started'),
    onSuccess: (e) => {
      idempotencyKey.current = crypto.randomUUID()
      onClose()
      navigate(`/t/${tenantId}/executions/${e.id}`)
    },
  })

  return (
    <Modal opened={opened} onClose={onClose} title={`Run ${automationName}`} size="lg">
      <Stack>
        {versions.data && runnable.length === 0 && (
          <Alert color="orange">This automation has no published version with a workflow. Publish one in the Studio first.</Alert>
        )}
        <Group grow align="flex-start">
          <Select
            label="Version"
            data={runnable.map((v) => ({ value: v.id, label: `v${v.versionNumber}${v.changeNotes ? ` · ${v.changeNotes}` : ''}` }))}
            value={versionId}
            onChange={setVersionId}
            allowDeselect={false}
          />
          <Select
            label="Environment"
            placeholder={required ? 'Choose one' : 'Default configuration'}
            data={(environments.data ?? []).filter((e) => e.status === 'ACTIVE').map((e) => ({ value: e.id, label: e.stopped ? `${e.name} (stopped)` : e.name, disabled: e.stopped }))}
            value={environmentId}
            onChange={setEnvironmentId}
            required={required}
            clearable
          />
          <NumberInput label="Priority" min={0} max={100} value={priority} onChange={setPriority} />
        </Group>
        <JsonInput
          label="Inputs"
          description={
            inputArgs.length === 0
              ? 'This workflow takes no inputs.'
              : inputArgs.map((a) => `${a.name}: ${a.type}${a.required ? ' (required)' : ''}`).join(' · ')
          }
          value={inputs}
          onChange={(text) => setInputs({ versionId, text })}
          autosize
          minRows={4}
          maxRows={16}
          formatOnBlur
          error={parseError}
        />
        <Text size="xs" c="dimmed">
          The execution runs with your permissions. Inputs are checked before it is queued; invalid inputs fail it at once with the
          reasons.
        </Text>
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button onClick={() => start.mutate(undefined)} loading={start.isPending} disabled={!versionId || !!parseError || (required && !environmentId)}>
            Run
          </Button>
        </Group>
      </Stack>
    </Modal>
  )
}
