import { Button, Checkbox, Group, Modal, MultiSelect, NumberInput, Select, Stack, Switch, Text, TextInput } from '@mantine/core'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { useApi } from '../api/client'
import { tenantApi } from '../api/hooks'
import type { AlertKind, AlertRule, AlertRuleInput, Severity } from '../api/operations'
import type { Automation, AutomationVersion, Environment, Page, Role } from '../api/types'
import { QueryState } from './common'
import { useActionMutation } from './helpers'

const ADMINISTRATOR = '00000000-0000-7000-8000-000000000001'

export function AlertRuleModal({ tenantId, rule, onClose }: { tenantId: string; rule: AlertRule | null; onClose: () => void }) {
  const api = useApi()
  const kinds = useQuery({ queryKey: ['tenant', tenantId, 'alert-kinds'], queryFn: () => api.get<AlertKind[]>(tenantApi(tenantId, '/alert-kinds')) })
  return (
    <Modal opened onClose={onClose} title={rule ? 'Change rule' : 'New rule'} size="lg">
      <QueryState query={kinds}>{(known) => <RuleForm tenantId={tenantId} rule={rule} kinds={known} onClose={onClose} />}</QueryState>
    </Modal>
  )
}

function RuleForm({ tenantId, rule, kinds, onClose }: { tenantId: string; rule: AlertRule | null; kinds: AlertKind[]; onClose: () => void }) {
  const api = useApi()
  const [values, setValues] = useState<AlertRuleInput>(
    rule ?? { name: '', kind: '', workspaceId: null, automationId: null, minutes: null, threshold: null, severity: 'WARNING', recipientRoleIds: [ADMINISTRATOR], enabled: true, action: null },
  )
  const change = (changes: Partial<AlertRuleInput>) => setValues((v) => ({ ...v, ...changes }))
  const kind = kinds.find((k) => k.code === values.kind)
  const roles = useQuery({ queryKey: ['tenant', tenantId, 'roles'], queryFn: () => api.get<Role[]>(tenantApi(tenantId, '/roles')), retry: false })
  const automations = useQuery({
    queryKey: ['tenant', tenantId, 'automations', 'all'],
    queryFn: () => api.get<Page<Automation>>(tenantApi(tenantId, '/automations?size=200&status=ACTIVE')),
  })
  const environments = useQuery({ queryKey: ['tenant', tenantId, 'environments'], queryFn: () => api.get<Environment[]>(tenantApi(tenantId, '/environments')) })
  const versions = useQuery({
    queryKey: ['tenant', tenantId, 'automations', values.action?.automationId, 'versions'],
    queryFn: () => api.get<AutomationVersion[]>(tenantApi(tenantId, `/automations/${values.action?.automationId}/versions`)),
    enabled: !!values.action?.automationId,
  })
  const invalidate = [['tenant', tenantId]]
  const save = useActionMutation({
    action: () => {
      const { name, workspaceId, automationId, minutes, threshold, severity, recipientRoleIds, enabled, action } = values
      const body = { name, kind: values.kind, workspaceId: automationId ? null : workspaceId, automationId, minutes, threshold, severity, recipientRoleIds, enabled, action }
      return rule
        ? api.put<AlertRule>(tenantApi(tenantId, `/alert-rules/${rule.id}`), { rule: body, version: rule.version })
        : api.post<AlertRule>(tenantApi(tenantId, '/alert-rules'), body)
    },
    invalidate,
    successMessage: 'Rule saved',
    onSuccess: onClose,
  })
  const remove = useActionMutation({
    action: () => api.del(tenantApi(tenantId, `/alert-rules/${rule?.id}`)),
    invalidate,
    successMessage: 'Rule deleted',
    onSuccess: onClose,
  })
  const names = (automations.data?.items ?? []).map((a) => ({ value: a.id, label: a.name }))
  const complete = values.name.trim() && kind && (!values.action || (values.action.automationId && values.action.versionNumber && values.action.argument))
  return (
    <Stack>
      <Select
        label="Looks for"
        data={kinds.map((k) => ({ value: k.code, label: k.label }))}
        value={values.kind || null}
        onChange={(code) => {
          const chosen = kinds.find((k) => k.code === code)
          if (chosen) change({ kind: chosen.code, name: values.name && values.name !== kind?.label ? values.name : chosen.label, severity: chosen.severity, minutes: chosen.minutes, threshold: chosen.threshold, ...(chosen.narrow ? {} : { automationId: null, workspaceId: null }) })
        }}
        allowDeselect={false}
        searchable
        required
      />
      {kind && (
        <Text size="sm" c="dimmed">
          {kind.description}
        </Text>
      )}
      <TextInput label="Name" value={values.name} onChange={(e) => change({ name: e.currentTarget.value })} maxLength={100} required />
      <Group grow align="flex-start">
        {kind?.thresholdLabel && <NumberInput label={kind.thresholdLabel} min={0} value={values.threshold ?? ''} onChange={(v) => change({ threshold: v === '' ? null : Number(v) })} />}
        {kind?.minutesLabel && <NumberInput label={kind.minutesLabel} min={1} max={43200} value={values.minutes ?? ''} onChange={(v) => change({ minutes: v === '' ? null : Number(v) })} />}
        <Select label="Severity" data={['INFO', 'WARNING', 'CRITICAL']} value={values.severity} onChange={(v) => v && change({ severity: v as Severity })} allowDeselect={false} />
      </Group>
      {kind?.narrow && (
        <Select label="Only this automation" placeholder="Every automation" data={names} value={values.automationId} onChange={(automationId) => change({ automationId })} clearable searchable />
      )}
      <MultiSelect
        label="Who is told"
        description="Members with these roles get a message in the platform."
        data={(roles.data ?? []).map((r) => ({ value: r.id, label: r.name }))}
        value={values.recipientRoleIds}
        onChange={(recipientRoleIds) => change({ recipientRoleIds })}
      />
      <Checkbox
        label="Start an automation, for example one that sends a mail"
        checked={values.action !== null}
        onChange={(e) => change({ action: e.currentTarget.checked ? { automationId: '', versionNumber: 0, environmentId: null, argument: 'alert' } : null })}
      />
      {values.action && (
        <Stack gap="xs" pl="lg">
          <Group grow align="flex-start">
            <Select
              label="Automation"
              data={names}
              value={values.action.automationId || null}
              onChange={(id) => id && change({ action: { ...values.action!, automationId: id, versionNumber: 0 } })}
              searchable
              required
            />
            <Select
              label="Version"
              data={(versions.data ?? []).filter((v) => v.status === 'PUBLISHED' && v.definitionHash).map((v) => ({ value: String(v.versionNumber), label: `v${v.versionNumber}` }))}
              value={values.action.versionNumber ? String(values.action.versionNumber) : null}
              onChange={(v) => v && change({ action: { ...values.action!, versionNumber: Number(v) } })}
              required
            />
          </Group>
          <Group grow align="flex-start">
            <Select
              label="Environment"
              placeholder="None"
              data={(environments.data ?? []).filter((e) => e.status === 'ACTIVE').map((e) => ({ value: e.id, label: e.name }))}
              value={values.action.environmentId}
              onChange={(environmentId) => change({ action: { ...values.action!, environmentId } })}
              clearable
            />
            <TextInput label="Argument for the alert" value={values.action.argument} onChange={(e) => change({ action: { ...values.action!, argument: e.currentTarget.value } })} required />
          </Group>
          <Text size="xs" c="dimmed">
            The argument gets an object with rule, severity, subject, message and openedAt. The automation runs with your authority.
          </Text>
        </Stack>
      )}
      <Switch label="Switched on" checked={values.enabled} onChange={(e) => change({ enabled: e.currentTarget.checked })} />
      <Group justify="space-between">
        {rule ? (
          <Button color="red" variant="subtle" loading={remove.isPending} onClick={() => window.confirm('Delete this rule and its alerts?') && remove.mutate(undefined)}>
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
  )
}
