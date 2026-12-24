import { Alert, Button, Group, Modal, MultiSelect, NumberInput, Stack, Switch, Text, Textarea } from '@mantine/core'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { useApi } from '../api/client'
import type { ExecutionPolicy } from '../api/governance'
import { tenantApi } from '../api/hooks'
import type { Environment, Role } from '../api/types'
import { useActionMutation } from './helpers'

/** Who and what may run in an environment. */
export function EnvironmentRulesModal({ tenantId, environment, onClose }: { tenantId: string; environment: Environment; onClose: () => void }) {
  const api = useApi()
  const [releaseRequired, setReleaseRequired] = useState(environment.releaseRequired)
  const [approvals, setApprovals] = useState<number | string>(environment.approvalsRequired)
  const [roles, setRoles] = useState<string[]>(environment.runnerRoleIds)
  const [adopt, setAdopt] = useState(true)
  const known = useQuery({ queryKey: ['tenant', tenantId, 'roles'], queryFn: () => api.get<Role[]>(tenantApi(tenantId, '/roles')), retry: false })
  const save = useActionMutation({
    action: () =>
      api.put<Environment>(tenantApi(tenantId, `/environments/${environment.id}/rules`), {
        releaseRequired,
        approvalsRequired: Number(approvals) || 1,
        runnerRoleIds: roles,
        adopt,
        version: environment.version,
      }),
    invalidate: [['tenant', tenantId]],
    successMessage: 'Rules saved',
    onSuccess: onClose,
  })
  const begins = releaseRequired && !environment.releaseRequired
  return (
    <Modal opened onClose={onClose} title={`Rules for ${environment.name}`} size="lg">
      <Stack>
        <Switch
          label="Only released versions may run here"
          description="Somebody asks for the release, others approve it. Whoever asked or published the version cannot approve."
          checked={releaseRequired}
          onChange={(e) => setReleaseRequired(e.currentTarget.checked)}
        />
        {releaseRequired && <NumberInput label="Approvals needed" min={1} max={5} value={approvals} onChange={setApprovals} w={180} />}
        {begins && (
          <Switch
            label="What runs here regularly counts as released"
            description="The versions that triggers and queues use now. Otherwise they stop until somebody releases them."
            checked={adopt}
            onChange={(e) => setAdopt(e.currentTarget.checked)}
          />
        )}
        <MultiSelect
          label="Only members with these roles may run automations here"
          description="Empty: everybody who may run the automation. For triggers and queues, the role of their owner counts."
          data={(known.data ?? []).map((r) => ({ value: r.id, label: r.name }))}
          value={roles}
          onChange={setRoles}
          clearable
        />
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button loading={save.isPending} onClick={() => save.mutate(undefined)}>
            Save
          </Button>
        </Group>
      </Stack>
    </Modal>
  )
}

/** Stops new executions in an environment. */
export function StopEnvironmentModal({ tenantId, environment, onClose }: { tenantId: string; environment: Environment; onClose: () => void }) {
  const api = useApi()
  const [reason, setReason] = useState('')
  const stop = useActionMutation({
    action: () => api.post<Environment>(tenantApi(tenantId, `/environments/${environment.id}/stop`), { reason }),
    invalidate: [['tenant', tenantId]],
    successMessage: `No new executions start in ${environment.name}`,
    onSuccess: onClose,
  })
  return (
    <Modal opened onClose={onClose} title={`Stop ${environment.name}`}>
      <Stack>
        <Text size="sm">No new executions start until somebody resumes the environment. Items in queues wait. What runs already continues.</Text>
        <Textarea label="Reason" required value={reason} onChange={(e) => setReason(e.currentTarget.value)} maxLength={500} data-autofocus />
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button color="red" disabled={!reason.trim()} loading={stop.isPending} onClick={() => stop.mutate(undefined)}>
            Stop new executions
          </Button>
        </Group>
      </Stack>
    </Modal>
  )
}

/** Without this rule, an execution without an environment would escape the rules for environments. */
export function EnvironmentRequired({ tenantId, canManage }: { tenantId: string; canManage: boolean }) {
  const api = useApi()
  const policy = useQuery({
    queryKey: ['tenant', tenantId, 'execution-policy'],
    queryFn: () => api.get<ExecutionPolicy>(tenantApi(tenantId, '/execution-policy')),
  })
  const save = useActionMutation({
    action: (environmentRequired: boolean) =>
      api.put<ExecutionPolicy>(tenantApi(tenantId, '/execution-policy'), { environmentRequired, version: policy.data?.version ?? 0 }),
    invalidate: [['tenant', tenantId, 'execution-policy']],
    successMessage: 'Saved',
  })
  if (!policy.data) return null
  return (
    <Alert mt="lg" color={policy.data.environmentRequired ? 'gray' : 'blue'}>
      <Switch
        label="Every execution needs an environment"
        description="Without this, somebody can run an automation without choosing one, and no environment's rules apply."
        checked={policy.data.environmentRequired}
        disabled={!canManage || save.isPending}
        onChange={(e) => save.mutate(e.currentTarget.checked)}
      />
    </Alert>
  )
}
