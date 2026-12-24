import { ActionIcon, Button, Card, Checkbox, Group, Select, Stack, Text, Textarea, TextInput } from '@mantine/core'
import { IconPlus, IconTrash } from '@tabler/icons-react'
import { useQuery } from '@tanstack/react-query'
import { useApi } from '../api/client'
import { tenantApi, useAccess } from '../api/hooks'
import type { Automation, AutomationVersion, Connection, DocumentType, Page } from '../api/types'
import { toolName } from './model'
import type { FieldSpec, ValidationIssue } from './types'

type Tool = { name: string; description: string; automationId: string; version: number | null; approval: boolean }
type Answer = { name: string; type: string; description: string }
type Props = {
  tenantId: string
  automationId: string
  field: FieldSpec
  value: unknown
  onChange: (value: unknown) => void
  issues: ValidationIssue[]
  readOnly: boolean
}

function list<T>(value: unknown): T[] {
  return Array.isArray(value) ? (value as T[]) : []
}

function ToolCard({ tenantId, automationId, tool, taken, onChange, onRemove, readOnly }: { tenantId: string; automationId: string; tool: Tool; taken: string[]; onChange: (t: Tool) => void; onRemove: () => void; readOnly: boolean }) {
  const api = useApi()
  const automations = useQuery({
    queryKey: ['tenant', tenantId, 'automations', 'picker'],
    queryFn: () => api.get<Page<Automation>>(tenantApi(tenantId, '/automations?size=200')),
  })
  const versions = useQuery({
    queryKey: ['tenant', tenantId, 'automations', tool.automationId, 'versions'],
    queryFn: () => api.get<AutomationVersion[]>(tenantApi(tenantId, `/automations/${tool.automationId}/versions`)),
    enabled: !!tool.automationId,
  })
  const published = (versions.data ?? []).filter((v) => v.status === 'PUBLISHED')
  return (
    <Card withBorder padding="xs">
      <Stack gap={6}>
        <Group gap={6} wrap="nowrap">
          <Select
            aria-label="Workflow"
            placeholder="Workflow"
            searchable
            style={{ flex: 1 }}
            data={(automations.data?.items ?? []).filter((a) => a.id !== automationId && a.latestVersion !== null).map((a) => ({ value: a.id, label: a.name }))}
            value={tool.automationId || null}
            onChange={(v) => {
              const chosen = automations.data?.items.find((a) => a.id === v)
              onChange({ ...tool, automationId: v ?? '', version: chosen?.latestVersion ?? null, name: chosen ? toolName(chosen.name, taken) : tool.name, description: tool.description || (chosen?.description ?? '') })
            }}
            readOnly={readOnly}
          />
          <Select aria-label="Version" placeholder="v" w={76} data={published.map((v) => ({ value: String(v.versionNumber), label: `v${v.versionNumber}` }))} value={tool.version ? String(tool.version) : null} onChange={(v) => onChange({ ...tool, version: v ? Number(v) : null })} readOnly={readOnly} />
          {!readOnly && (
            <ActionIcon variant="subtle" color="red" aria-label="Remove tool" onClick={onRemove}>
              <IconTrash size={16} />
            </ActionIcon>
          )}
        </Group>
        <TextInput aria-label="Tool name" placeholder="name for the model" value={tool.name} onChange={(e) => onChange({ ...tool, name: e.currentTarget.value })} readOnly={readOnly} spellCheck={false} />
        <Textarea aria-label="What it does" placeholder="What it does and when to use it. The model chooses by this." value={tool.description} onChange={(e) => onChange({ ...tool, description: e.currentTarget.value })} readOnly={readOnly} autosize minRows={2} />
        <Checkbox label="A person approves every use" checked={tool.approval} onChange={(e) => onChange({ ...tool, approval: e.currentTarget.checked })} disabled={readOnly} size="xs" />
      </Stack>
    </Card>
  )
}

/** Settings of the activities that use documents and language models. */
export function IntelligenceField({ tenantId, automationId, field, value, onChange, issues, readOnly }: Props) {
  const api = useApi()
  const { permissions } = useAccess(tenantId)
  const connections = useQuery({
    queryKey: ['tenant', tenantId, 'connections'],
    queryFn: () => api.get<Connection[]>(tenantApi(tenantId, '/connections')),
    enabled: field.kind === 'AI_CONNECTION_REF' && permissions.can('connection:read'),
  })
  const types = useQuery({
    queryKey: ['tenant', tenantId, 'document-types'],
    queryFn: () => api.get<DocumentType[]>(tenantApi(tenantId, '/document-types')),
    enabled: field.kind === 'DOCUMENT_TYPE_REF',
  })
  const error = issues.map((i) => i.message).join(' ') || undefined
  const text = typeof value === 'string' ? value : ''
  const common = { label: field.label, description: field.help ?? undefined, error, readOnly, required: field.required }

  if (field.kind === 'AI_CONNECTION_REF') {
    const names = [...new Set((connections.data ?? []).filter((c) => c.connector === 'ai').map((c) => c.name))]
    return permissions.can('connection:read') ? (
      <Select {...common} data={text && !names.includes(text) ? [...names, text] : names} value={text || null} onChange={(v) => onChange(v ?? undefined)} nothingFoundMessage="Connect an AI model on the Connections page first" />
    ) : (
      <TextInput {...common} value={text} onChange={(e) => onChange(e.currentTarget.value)} />
    )
  }
  if (field.kind === 'DOCUMENT_TYPE_REF') {
    const known = (types.data ?? []).map((t) => ({ value: t.key, label: t.name }))
    return <Select {...common} clearable placeholder="Recognize it" data={text && !known.some((k) => k.value === text) ? [...known, { value: text, label: text }] : known} value={text || null} onChange={(v) => onChange(v ?? undefined)} />
  }
  const set = <T,>(items: T[]) => onChange(items.length ? items : undefined)
  const heading = (
    <div>
      <Text size="sm" fw={500}>
        {field.label}
        {field.required && ' *'}
      </Text>
      {field.help && (
        <Text size="xs" c="dimmed">
          {field.help}
        </Text>
      )}
    </div>
  )
  const problem = error && (
    <Text size="xs" c="red">
      {error}
    </Text>
  )
  if (field.kind === 'AGENT_TOOLS') {
    const tools = list<Tool>(value)
    return (
      <Stack gap={6}>
        {heading}
        {tools.map((t, i) => (
          <ToolCard key={i} tenantId={tenantId} automationId={automationId} tool={t} taken={tools.filter((_, j) => j !== i).map((x) => x.name)} readOnly={readOnly} onChange={(next) => set(tools.map((x, j) => (j === i ? next : x)))} onRemove={() => set(tools.filter((_, j) => j !== i))} />
        ))}
        {!readOnly && (
          <Button size="compact-xs" variant="light" leftSection={<IconPlus size={14} />} style={{ alignSelf: 'flex-start' }} onClick={() => set([...tools, { name: '', description: '', automationId: '', version: null, approval: true }])}>
            Add tool
          </Button>
        )}
        {problem}
      </Stack>
    )
  }
  const answers = list<Answer>(value)
  return (
    <Stack gap={6}>
      {heading}
      {answers.map((a, i) => {
        const patch = (next: Partial<Answer>) => set(answers.map((x, j) => (j === i ? { ...x, ...next } : x)))
        return (
          <Group key={i} gap={6} wrap="nowrap">
            <TextInput aria-label="Name" placeholder="name" value={a.name} onChange={(e) => patch({ name: e.currentTarget.value })} readOnly={readOnly} w={100} spellCheck={false} />
            <Select aria-label="Type" data={['STRING', 'NUMBER', 'INTEGER', 'BOOLEAN']} value={a.type} onChange={(v) => patch({ type: v ?? 'STRING' })} allowDeselect={false} readOnly={readOnly} w={105} />
            <TextInput aria-label="Meaning" placeholder="what it means" value={a.description} onChange={(e) => patch({ description: e.currentTarget.value })} readOnly={readOnly} style={{ flex: 1 }} />
            {!readOnly && (
              <ActionIcon variant="subtle" color="red" aria-label="Remove value" onClick={() => set(answers.filter((_, j) => j !== i))}>
                <IconTrash size={16} />
              </ActionIcon>
            )}
          </Group>
        )
      })}
      {!readOnly && (
        <Button size="compact-xs" variant="light" leftSection={<IconPlus size={14} />} style={{ alignSelf: 'flex-start' }} onClick={() => set([...answers, { name: `value${answers.length + 1}`, type: 'STRING', description: '' }])}>
          Add value
        </Button>
      )}
      {problem}
    </Stack>
  )
}
