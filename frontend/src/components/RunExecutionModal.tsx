import { Alert, Button, Group, Modal, NumberInput, Select, Stack, Text } from '@mantine/core'
import { useQuery } from '@tanstack/react-query'
import { useMemo, useRef, useState } from 'react'
import { useNavigate } from 'react-router'
import { useApi } from '../api/client'
import { tenantApi } from '../api/hooks'
import type { ExecutionPolicy } from '../api/governance'
import type { AutomationVersion, Environment, Execution } from '../api/types'
import type { Argument } from '../studio/types'
import { Row } from './common'
import { useActionMutation } from './helpers'
import { InputFields } from './InputFields'
import { useInputs } from './inputs'

type VersionDetail = AutomationVersion & { definition: { arguments?: Argument[] } | null }

/** Starts an execution of a published version: version, environment, inputs and priority. */
export function RunExecutionModal({
  tenantId,
  automationId,
  automationName,
  opened,
  onClose,
  like,
}: {
  tenantId: string
  automationId: string
  automationName: string
  opened: boolean
  onClose: () => void
  /** An earlier execution whose choices and inputs are filled in. */
  like?: Execution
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
  const same = runnable.find((v) => v.versionNumber === like?.versionNumber)?.id
  const versionId = chosenVersionId ?? same ?? latest
  const [environmentId, setEnvironmentId] = useState(like?.environmentId ?? null)
  const [priority, setPriority] = useState<number | string>(like?.priority ?? 50)
  // One key per attempt: a double click or a retried request starts one execution.
  const idempotencyKey = useRef(crypto.randomUUID())

  const version = useQuery({
    queryKey: ['tenant', tenantId, 'automations', automationId, 'versions', versionId],
    queryFn: () => api.get<VersionDetail>(tenantApi(tenantId, `/automations/${automationId}/versions/${versionId}`)),
    enabled: opened && !!versionId,
  })
  const inputs = useInputs(version.data?.definition?.arguments ?? [], null, like?.inputs ?? {})

  const start = useActionMutation({
    action: (collected: Record<string, unknown>) =>
      api.postWithHeaders<Execution>(tenantApi(tenantId, '/executions'), {
        automationId,
        versionNumber: runnable.find((v) => v.id === versionId)?.versionNumber,
        environmentId,
        inputs: collected,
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

  const run = () => {
    const collected = inputs.collect()
    if (collected) start.mutate(collected)
  }

  return (
    <Modal opened={opened} onClose={onClose} title={`Run ${automationName}`} size="lg">
      <Stack>
        {versions.data && runnable.length === 0 && (
          <Alert color="orange">This automation has no published version with a workflow. Publish one in the Studio first.</Alert>
        )}
        <Row>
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
        </Row>
        {version.data && <InputFields state={inputs} />}
        <Text size="xs" c="dimmed">
          The execution runs with your permissions. Inputs are checked before it is queued; invalid inputs fail it at once with the
          reasons.
        </Text>
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button onClick={run} loading={start.isPending} disabled={!version.data || inputs.wrong || (required && !environmentId)}>
            Run
          </Button>
        </Group>
      </Stack>
    </Modal>
  )
}
