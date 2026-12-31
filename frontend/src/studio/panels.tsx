import {
  ActionIcon,
  Alert,
  Badge,
  Button,
  Card,
  Checkbox,
  Divider,
  Group,
  MultiSelect,
  NumberInput,
  ScrollArea,
  Select,
  Stack,
  Switch,
  Table,
  Tabs,
  Text,
  TextInput,
  Textarea,
  Tooltip,
  UnstyledButton,
} from '@mantine/core'
import { IconAlertTriangle, IconCircleX, IconPlus, IconTrash } from '@tabler/icons-react'
import { useQuery } from '@tanstack/react-query'
import { useMemo, useState, type ReactNode } from 'react'
import { useApi } from '../api/client'
import { tenantApi, useAccess } from '../api/hooks'
import type { Automation, AutomationVersion, Connection, Connector, Page } from '../api/types'
import { ExpressionInput, FieldEditor, MappingRows, type FieldContext } from './fields'
import { IntelligenceField } from './IntelligenceFields'
import { categoryColors, DRAG_TYPE, INTELLIGENCE_KINDS, portsOf } from './model'
import {
  DATA_TYPES,
  type ActivitySpec,
  type Argument,
  type Credential,
  type DataType,
  type ErrorPolicy,
  type Parameter,
  type ValidationIssue,
  type Variable,
  type VersionDetail,
  type WorkflowDefinition,
  type WorkflowNode,
} from './types'

// ---------------------------------------------------------------------------------------------
// Palette
// ---------------------------------------------------------------------------------------------

export function Palette({
  activities,
  readOnly,
  onAdd,
}: {
  activities: ActivitySpec[]
  readOnly: boolean
  onAdd: (type: string) => void
}) {
  const [filter, setFilter] = useState('')
  const groups = useMemo(() => {
    const visible = activities.filter(
      (a) => a.type !== 'start' && (filter === '' || `${a.label} ${a.description}`.toLowerCase().includes(filter.toLowerCase())),
    )
    const map = new Map<string, ActivitySpec[]>()
    visible.forEach((a) => map.set(a.category, [...(map.get(a.category) ?? []), a]))
    return [...map.entries()]
  }, [activities, filter])

  return (
    <Stack gap="xs" h="100%">
      <TextInput size="xs" placeholder="Search activities" value={filter} onChange={(e) => setFilter(e.currentTarget.value)} aria-label="Search activities" />
      <ScrollArea style={{ flex: 1 }} type="auto">
        <Stack gap="sm" pr="xs">
          {groups.map(([category, items]) => (
            <div key={category}>
              <Text size="xs" fw={700} c="dimmed" tt="uppercase" mb={4}>
                {category}
              </Text>
              <Stack gap={4}>
                {items.map((a) => (
                  <Tooltip key={a.type} label={a.runtimeNote ? `${a.description} ${a.runtimeNote}` : a.description} multiline w={260} openDelay={400} position="right">
                    <Card
                      withBorder
                      padding={6}
                      className="studio-palette-item"
                      draggable={!readOnly}
                      onDragStart={(e) => {
                        e.dataTransfer.setData(DRAG_TYPE, a.type)
                        e.dataTransfer.effectAllowed = 'move'
                      }}
                      onDoubleClick={() => !readOnly && onAdd(a.type)}
                      // The same without a mouse: Tab to the activity, Enter to add it.
                      role="button"
                      tabIndex={readOnly ? undefined : 0}
                      aria-label={`Add ${a.label}`}
                      aria-disabled={readOnly || undefined}
                      onKeyDown={(e) => {
                        if (readOnly || (e.key !== 'Enter' && e.key !== ' ')) return
                        e.preventDefault()
                        onAdd(a.type)
                      }}
                      style={{ borderLeft: `3px solid var(--mantine-color-${categoryColors[a.category] ?? 'gray'}-6)` }}
                      data-testid={`palette-${a.type}`}
                    >
                      <Group gap={4} justify="space-between" wrap="nowrap">
                        <Text size="xs" fw={500}>
                          {a.label}
                        </Text>
                        {a.runtime === 'DESIGN_ONLY' && (
                          <Badge size="xs" flex="none" variant="outline" color="gray" tt="none">
                            design only
                          </Badge>
                        )}
                      </Group>
                    </Card>
                  </Tooltip>
                ))}
              </Stack>
            </div>
          ))}
        </Stack>
      </ScrollArea>
      {!readOnly && (
        <Text size="xs" c="dimmed">
          Drag onto the canvas, or double-click to add. With the keyboard: Enter.
        </Text>
      )}
    </Stack>
  )
}

// ---------------------------------------------------------------------------------------------
// Activity properties
// ---------------------------------------------------------------------------------------------

function IssueList({ issues }: { issues: ValidationIssue[] }) {
  if (issues.length === 0) return null
  return (
    <Stack gap={4}>
      {issues.map((i, index) => (
        <Group key={index} gap={6} wrap="nowrap" align="flex-start">
          {i.severity === 'ERROR' ? (
            <IconCircleX size={16} color="var(--mantine-color-red-6)" style={{ flexShrink: 0, marginTop: 2 }} />
          ) : (
            <IconAlertTriangle size={16} color="var(--mantine-color-yellow-7)" style={{ flexShrink: 0, marginTop: 2 }} />
          )}
          <Text size="xs">{i.message}</Text>
        </Group>
      ))}
    </Stack>
  )
}

function ErrorPolicyEditor({
  policy,
  spec,
  onChange,
  readOnly,
}: {
  policy: ErrorPolicy | null | undefined
  spec: ActivitySpec
  onChange: (policy: ErrorPolicy | undefined) => void
  readOnly: boolean
}) {
  const retry = policy?.retry ?? null
  const set = (next: ErrorPolicy) => onChange(next.timeoutSeconds == null && !next.retry ? undefined : next)
  return (
    <Stack gap="xs">
      <Text size="sm" fw={600}>
        Error policy
      </Text>
      {spec.supportsTimeout && (
        <NumberInput
          label="Timeout (seconds)"
          description="Fails the activity when it takes longer. Leave empty for no timeout."
          value={policy?.timeoutSeconds ?? ''}
          min={1}
          allowDecimal={false}
          readOnly={readOnly}
          onChange={(v) => set({ ...policy, timeoutSeconds: typeof v === 'number' ? v : null })}
        />
      )}
      {spec.supportsRetry && (
        <>
          <Switch
            label="Retry on failure"
            checked={!!retry}
            disabled={readOnly}
            onChange={(e) =>
              set({
                ...policy,
                retry: e.currentTarget.checked ? { maxAttempts: 3, initialIntervalSeconds: 5, backoffCoefficient: 2 } : null,
              })
            }
          />
          {retry && (
            <Group grow gap="xs">
              <NumberInput label="Attempts" min={1} max={10} value={retry.maxAttempts} readOnly={readOnly} allowDecimal={false} onChange={(v) => set({ ...policy, retry: { ...retry, maxAttempts: Number(v) || 1 } })} />
              <NumberInput label="First wait (s)" min={0} value={retry.initialIntervalSeconds} readOnly={readOnly} allowDecimal={false} onChange={(v) => set({ ...policy, retry: { ...retry, initialIntervalSeconds: Number(v) || 0 } })} />
              <NumberInput label="Backoff ×" min={1} max={10} step={0.5} value={retry.backoffCoefficient} readOnly={readOnly} onChange={(v) => set({ ...policy, retry: { ...retry, backoffCoefficient: Number(v) || 1 } })} />
            </Group>
          )}
        </>
      )}
    </Stack>
  )
}

/** Automation, version and contract-driven input/output mappings for "Run sub-workflow". */
function SubWorkflowFields({
  tenantId,
  automationId,
  node,
  issues,
  ctx,
  setConfig,
}: {
  tenantId: string
  automationId: string
  node: WorkflowNode
  issues: ValidationIssue[]
  ctx: FieldContext
  setConfig: (field: string, value: unknown) => void
}) {
  const api = useApi()
  const config = node.config ?? {}
  const target = typeof config.automationId === 'string' ? config.automationId : ''
  const versionNumber = typeof config.version === 'number' ? config.version : null
  const automations = useQuery({
    queryKey: ['tenant', tenantId, 'automations', 'picker'],
    queryFn: () => api.get<Page<Automation>>(tenantApi(tenantId, '/automations?size=200')),
  })
  const versions = useQuery({
    queryKey: ['tenant', tenantId, 'automations', target, 'versions'],
    queryFn: () => api.get<AutomationVersion[]>(tenantApi(tenantId, `/automations/${target}/versions`)),
    enabled: !!target,
  })
  const published = (versions.data ?? []).filter((v) => v.status === 'PUBLISHED')
  const selectedVersion = published.find((v) => v.versionNumber === versionNumber)
  const detail = useQuery({
    queryKey: ['tenant', tenantId, 'automations', target, 'versions', selectedVersion?.id],
    queryFn: () => api.get<VersionDetail>(tenantApi(tenantId, `/automations/${target}/versions/${selectedVersion!.id}`)),
    enabled: !!selectedVersion,
  })
  const contract = detail.data?.definition?.arguments ?? []
  const fieldIssues = (name: string) => issues.filter((i) => i.field === name)
  const message = (name: string) => fieldIssues(name).map((i) => i.message).join(' ') || undefined
  const variables = (ctx.definition.variables ?? []).map((v) => ({ value: v.name, label: `${v.name} (${v.type.toLowerCase()})` }))
  const outputs = (config.outputs ?? {}) as Record<string, string>
  // stored as variable -> OUT argument; edited per OUT argument
  const variableFor = (out: string) => Object.entries(outputs).find(([, o]) => o === out)?.[0] ?? ''

  return (
    <Stack gap="sm">
      <Select
        label="Automation"
        required
        searchable
        data={(automations.data?.items ?? []).filter((a) => a.id !== automationId).map((a) => ({ value: a.id, label: `${a.name} (${a.projectName})` }))}
        value={target || null}
        onChange={(v) => {
          setConfig('automationId', v ?? undefined)
          setConfig('version', undefined)
        }}
        error={message('automationId')}
        readOnly={ctx.readOnly}
      />
      <Select
        label="Version"
        required
        description="Only published versions can be run. Versions are pinned so runs are reproducible."
        data={published.map((v) => ({ value: String(v.versionNumber), label: `v${v.versionNumber}${v.changeNotes ? ` — ${v.changeNotes}` : ''}` }))}
        value={versionNumber ? String(versionNumber) : null}
        onChange={(v) => setConfig('version', v ? Number(v) : undefined)}
        error={message('version')}
        readOnly={ctx.readOnly}
        disabled={!target}
        nothingFoundMessage="No published versions"
      />
      <MappingRows
        label="Inputs"
        keys={contract.filter((a) => a.direction === 'IN').map((a) => ({ name: a.name, hint: `${a.type.toLowerCase()}${a.required ? ', required' : ''}` }))}
        value={(config.inputs ?? {}) as Record<string, string>}
        onChange={(v) => setConfig('inputs', v)}
        readOnly={ctx.readOnly}
        emptyText={selectedVersion ? 'The selected version takes no inputs.' : 'Choose a version to map its inputs.'}
        renderValue={(_key, current, set) => <ExpressionInput aria-label="Input expression" value={current} onChange={set} readOnly={ctx.readOnly} />}
      />
      {message('inputs') && (
        <Text size="xs" c="red">
          {message('inputs')}
        </Text>
      )}
      <MappingRows
        label="Store outputs"
        keys={contract.filter((a) => a.direction === 'OUT').map((a) => ({ name: a.name, hint: a.type.toLowerCase() }))}
        value={Object.fromEntries(Object.entries(outputs).map(([variable, out]) => [out, variable]))}
        onChange={(byOutput) => {
          const next = Object.fromEntries(Object.entries(byOutput ?? {}).map(([out, variable]) => [variable, out]))
          setConfig('outputs', Object.keys(next).length ? next : undefined)
        }}
        readOnly={ctx.readOnly}
        emptyText={selectedVersion ? 'The selected version returns no outputs.' : 'Choose a version to store its outputs.'}
        renderValue={(key, _current, set) => (
          <Select aria-label="Store in variable" placeholder="variable" data={variables} value={variableFor(key) || null} onChange={(v) => set(v ?? '')} clearable readOnly={ctx.readOnly} />
        )}
      />
      {message('outputs') && (
        <Text size="xs" c="red">
          {message('outputs')}
        </Text>
      )}
    </Stack>
  )
}

/** Connector, operation and inputs, all described by the connector's manifest (ADR-0011). */
function ConnectorFields({
  tenantId,
  node,
  spec,
  issues,
  ctx,
  onUpdate,
}: {
  tenantId: string
  node: WorkflowNode
  spec: ActivitySpec
  issues: ValidationIssue[]
  ctx: FieldContext
  onUpdate: (patch: Partial<WorkflowNode>) => void
}) {
  const api = useApi()
  const { permissions } = useAccess(tenantId)
  const connectors = useQuery({
    queryKey: ['tenant', tenantId, 'connectors'],
    queryFn: () => api.get<Connector[]>(tenantApi(tenantId, '/connectors')),
    staleTime: Infinity,
  })
  const connections = useQuery({
    queryKey: ['tenant', tenantId, 'connections'],
    queryFn: () => api.get<Connection[]>(tenantApi(tenantId, '/connections')),
    enabled: permissions.can('connection:read'),
  })
  const config = node.config ?? {}
  const text = (name: string) => (typeof config[name] === 'string' ? (config[name] as string) : '')
  const change = (patch: Record<string, unknown>) =>
    onUpdate({ config: Object.fromEntries(Object.entries({ ...config, ...patch }).filter(([, v]) => v !== undefined)) })
  const message = (name: string) =>
    issues
      .filter((i) => i.field === name)
      .map((i) => i.message)
      .join(' ') || undefined
  const connector = connectors.data?.find((c) => c.key === text('connector'))
  const operation = connector?.operations.find((o) => o.name === text('operation'))
  const inputs = (config.inputs ?? {}) as Record<string, string>
  const setInput = (name: string, value: string) => {
    const next = { ...inputs, [name]: value }
    if (value === '') delete next[name]
    change({ inputs: Object.keys(next).length ? next : undefined })
  }
  const names = [...new Set((connections.data ?? []).filter((c) => c.connector === connector?.key).map((c) => c.name))]
  const chosen = text('connection')
  return (
    <Stack gap="sm">
      <Select
        label="Connector"
        required
        data={(connectors.data ?? []).map((c) => ({ value: c.key, label: c.name }))}
        value={text('connector') || null}
        onChange={(v) => {
          const found = connectors.data?.find((c) => c.key === v)
          change({
            connector: v ?? undefined,
            connectorVersion: found ? Number(found.version.split('.')[0]) : undefined,
            operation: undefined,
            connection: undefined,
            inputs: undefined,
          })
        }}
        description={connector?.description}
        error={message('connector') ?? message('connectorVersion')}
        readOnly={ctx.readOnly}
        allowDeselect={false}
      />
      {permissions.can('connection:read') ? (
        <Select
          label="Connection"
          required
          data={chosen && !names.includes(chosen) ? [...names, chosen] : names}
          value={chosen || null}
          onChange={(v) => change({ connection: v ?? undefined })}
          description="One for the run's environment is used first."
          error={message('connection')}
          readOnly={ctx.readOnly}
          disabled={!connector}
          nothingFoundMessage="No connections for this connector yet"
        />
      ) : (
        <TextInput
          label="Connection"
          required
          value={chosen}
          onChange={(e) => change({ connection: e.currentTarget.value })}
          description="The connection's name (you cannot list connections)."
          error={message('connection')}
          readOnly={ctx.readOnly}
        />
      )}
      <Select
        label="Operation"
        required
        data={(connector?.operations ?? []).filter((o) => !o.internal).map((o) => ({ value: o.name, label: o.label }))}
        value={text('operation') || null}
        onChange={(v) => change({ operation: v ?? undefined, inputs: undefined })}
        description={operation?.description}
        error={message('operation')}
        readOnly={ctx.readOnly}
        disabled={!connector}
        allowDeselect={false}
      />
      {operation?.inputs.map((input) =>
        input.literal ? (
          <Textarea
            key={input.name}
            label={input.label}
            required={input.required}
            description={input.help}
            value={inputs[input.name] ?? ''}
            onChange={(e) => setInput(input.name, e.currentTarget.value)}
            readOnly={ctx.readOnly}
            autosize
            minRows={3}
            spellCheck={false}
            styles={{ input: { fontFamily: 'var(--mantine-font-family-monospace)' } }}
          />
        ) : (
          <ExpressionInput
            key={input.name}
            label={input.label}
            required={input.required}
            description={input.help}
            expectedType={input.type}
            value={inputs[input.name] ?? ''}
            onChange={(v) => setInput(input.name, v)}
            readOnly={ctx.readOnly}
          />
        ),
      )}
      {message('inputs') && (
        <Text size="xs" c="red">
          {message('inputs')}
        </Text>
      )}
      {operation && (
        <Text size="xs" c="dimmed">
          Result: {operation.outputs.map((o) => `${o.name} (${o.type.toLowerCase()})`).join(', ')}
          {!operation.repeatable && '. If the outcome cannot be confirmed, the execution stops as UNKNOWN instead of repeating it.'}
        </Text>
      )}
      {spec.fields
        .filter((f) => f.name === 'operationTimeoutSeconds' || f.name === 'resultVariable')
        .map((field) => (
          <FieldEditor
            key={field.name}
            field={field}
            value={config[field.name]}
            onChange={(v) => change({ [field.name]: v === '' ? undefined : v })}
            issues={issues.filter((i) => i.field === field.name)}
            ctx={ctx}
          />
        ))}
    </Stack>
  )
}

/** Where each output leads: the same as drawing a line, for people who do not use a mouse. */
export function NextActivities({ node, spec, ctx, onLead }: { node: WorkflowNode; spec: ActivitySpec | undefined; ctx: FieldContext; onLead: (port: string, target: string | null) => void }) {
  const ports = portsOf(node, spec)
  const targets = ctx.definition.nodes.filter((n) => n.id !== node.id && n.type !== 'start').map((n) => ({ value: n.id, label: n.label ? `${n.label} (${n.id})` : n.id }))
  return ports.map((p) => (
    <Select
      key={p.name}
      label={ports.length === 1 ? 'Goes on to' : `${p.label} goes on to`}
      placeholder="Not connected"
      clearable
      searchable
      nothingFoundMessage="No such activity"
      data={targets}
      value={(ctx.definition.connections ?? []).find((c) => c.source === node.id && c.sourcePort === p.name)?.target ?? null}
      readOnly={ctx.readOnly}
      onChange={(target) => onLead(p.name, target)}
    />
  ))
}

export function NodeProperties({
  tenantId,
  automationId,
  node,
  spec,
  issues,
  ctx,
  breakpoint,
  onBreakpoint,
  onUpdate,
  onLead,
  onDelete,
}: {
  tenantId: string
  automationId: string
  node: WorkflowNode
  spec: ActivitySpec | undefined
  issues: ValidationIssue[]
  ctx: FieldContext
  breakpoint: boolean
  onBreakpoint: (on: boolean) => void
  onUpdate: (patch: Partial<WorkflowNode>) => void
  onLead: (port: string, target: string | null) => void
  onDelete: () => void
}) {
  const setConfig = (field: string, value: unknown) => {
    const config = { ...node.config }
    if (value === undefined) delete config[field]
    else config[field] = value
    onUpdate({ config })
  }
  const nodeLevel = issues.filter((i) => !i.field || !spec?.fields.some((f) => f.name === i.field))
  return (
    <Stack gap="sm">
      <Group justify="space-between" wrap="nowrap">
        <div>
          <Text fw={600}>{spec?.label ?? node.type}</Text>
          <Text size="xs" c="dimmed">
            id {node.id}
          </Text>
        </div>
        {!ctx.readOnly && node.type !== 'start' && (
          <Tooltip label="Delete activity">
            <ActionIcon variant="subtle" color="red" onClick={onDelete} aria-label="Delete activity">
              <IconTrash size={18} />
            </ActionIcon>
          </Tooltip>
        )}
      </Group>
      {spec && (
        <Text size="xs" c="dimmed">
          {spec.description}
        </Text>
      )}
      {spec?.runtime === 'DESIGN_ONLY' && (
        <Alert color="gray" variant="light" p="xs">
          <Text size="xs">Design only: this activity can be configured and validated, but not run yet. {spec.runtimeNote}</Text>
        </Alert>
      )}
      {spec?.runtime === 'EXECUTABLE' && spec.runtimeNote && (
        <Text size="xs" c="dimmed" fs="italic">
          {spec.runtimeNote}
        </Text>
      )}
      <IssueList issues={nodeLevel} />
      <TextInput
        label="Label"
        value={node.label ?? ''}
        maxLength={100}
        readOnly={ctx.readOnly}
        onChange={(e) => onUpdate({ label: e.currentTarget.value })}
      />
      {spec?.type === 'invokeWorkflow' ? (
        <SubWorkflowFields tenantId={tenantId} automationId={automationId} node={node} issues={issues} ctx={ctx} setConfig={setConfig} />
      ) : spec?.type === 'connectorOperation' ? (
        <ConnectorFields tenantId={tenantId} node={node} spec={spec} issues={issues} ctx={ctx} onUpdate={onUpdate} />
      ) : (
        spec?.fields.map((field) => {
          const common = {
            field,
            value: node.config?.[field.name],
            onChange: (v: unknown) => setConfig(field.name, v === '' && !field.required ? undefined : v),
            issues: issues.filter((i) => i.field === field.name),
          }
          return INTELLIGENCE_KINDS.includes(field.kind) ? (
            <IntelligenceField key={field.name} {...common} tenantId={tenantId} automationId={automationId} readOnly={ctx.readOnly} />
          ) : (
            <FieldEditor key={field.name} {...common} ctx={ctx} />
          )
        })
      )}
      {spec && (spec.supportsRetry || spec.supportsTimeout) && (
        <>
          <Divider />
          <ErrorPolicyEditor
            policy={node.errorPolicy}
            spec={spec}
            readOnly={ctx.readOnly}
            onChange={(errorPolicy) => onUpdate({ errorPolicy: errorPolicy ?? null })}
          />
        </>
      )}
      <Divider />
      <NextActivities node={node} spec={spec} ctx={ctx} onLead={onLead} />
      <Checkbox
        label="Breakpoint (pause debug runs before this activity)"
        checked={breakpoint}
        onChange={(e) => onBreakpoint(e.currentTarget.checked)}
      />
    </Stack>
  )
}

// ---------------------------------------------------------------------------------------------
// Workflow properties
// ---------------------------------------------------------------------------------------------

function ListEditor<T>({
  items,
  onChange,
  create,
  addLabel,
  readOnly,
  render,
  empty,
}: {
  items: T[]
  onChange: (items: T[]) => void
  create: () => T
  addLabel: string
  readOnly: boolean
  render: (item: T, update: (patch: Partial<T>) => void) => ReactNode
  empty: string
}) {
  return (
    <Stack gap="xs">
      {items.length === 0 && (
        <Text size="xs" c="dimmed">
          {empty}
        </Text>
      )}
      {items.map((item, index) => (
        <Card key={index} withBorder padding="xs">
          <Stack gap={6}>
            {render(item, (patch) => onChange(items.map((x, i) => (i === index ? { ...x, ...patch } : x))))}
            {!readOnly && (
              <Button
                size="compact-xs"
                variant="subtle"
                color="red"
                leftSection={<IconTrash size={14} />}
                onClick={() => onChange(items.filter((_, i) => i !== index))}
                style={{ alignSelf: 'flex-end' }}
              >
                Remove
              </Button>
            )}
          </Stack>
        </Card>
      ))}
      {!readOnly && (
        <Button size="xs" variant="light" leftSection={<IconPlus size={14} />} onClick={() => onChange([...items, create()])} style={{ alignSelf: 'flex-start' }}>
          {addLabel}
        </Button>
      )}
    </Stack>
  )
}

function uniqueName(prefix: string, taken: string[]): string {
  for (let i = 1; ; i++) if (!taken.includes(`${prefix}${i}`)) return `${prefix}${i}`
}

function parseDefault(text: string, type: DataType): unknown {
  if (text.trim() === '') return undefined
  if (type === 'STRING') return text
  try {
    return JSON.parse(text)
  } catch {
    return text
  }
}

function formatDefault(value: unknown, type: DataType): string {
  if (value === undefined || value === null) return ''
  if (type === 'STRING' && typeof value === 'string') return value
  return JSON.stringify(value)
}

function DefaultValueInput({ arg, readOnly, onChange }: { arg: Argument; readOnly: boolean; onChange: (v: unknown) => void }) {
  const [typed, setTyped] = useState('')
  // The value is another one after a change was undone, or after an argument further up was removed.
  const current = JSON.stringify(parseDefault(typed, arg.type)) === JSON.stringify(arg.defaultValue ?? undefined)
  const text = current ? typed : formatDefault(arg.defaultValue, arg.type)
  return (
    <TextInput
      label="Default value"
      description={arg.type === 'STRING' ? 'Plain text.' : 'JSON, for example 10, true, ["a"] or {"k": 1}.'}
      size="xs"
      value={text}
      readOnly={readOnly}
      onChange={(e) => {
        setTyped(e.currentTarget.value)
        onChange(parseDefault(e.currentTarget.value, arg.type))
      }}
      styles={{ input: { fontFamily: 'var(--mantine-font-family-monospace)' } }}
    />
  )
}

export function WorkflowProperties({
  definition,
  issues,
  readOnly,
  roles,
  onChange,
}: {
  definition: WorkflowDefinition
  issues: ValidationIssue[]
  readOnly: boolean
  roles: { value: string; label: string }[] | null
  onChange: (patch: Partial<WorkflowDefinition>) => void
}) {
  const args = definition.arguments ?? []
  const variables = definition.variables ?? []
  const parameters = definition.parameters ?? []
  const credentials = definition.credentials ?? []
  const names = [...args.map((a) => a.name), ...variables.map((v) => v.name)]
  const typeSelect = (value: DataType, set: (t: DataType) => void) => (
    <Select label="Type" size="xs" data={DATA_TYPES} value={value} allowDeselect={false} readOnly={readOnly} onChange={(v) => set((v ?? 'ANY') as DataType)} />
  )
  const workflowIssues = issues.filter((i) => !i.nodeId)
  const count = (field: string) => workflowIssues.filter((i) => i.field === field || i.field?.startsWith(`${field}.`)).length

  const tabLabel = (label: string, field: string, n: number) => (
    <Group gap={4} wrap="nowrap">
      {label}
      {n > 0 && <Badge size="xs" flex="none" variant="light">{n}</Badge>}
      {count(field) > 0 && <Badge size="xs" flex="none" color="red">{count(field)}</Badge>}
    </Group>
  )

  return (
    <Stack gap="sm">
      <Text fw={600}>Workflow properties</Text>
      <IssueList issues={workflowIssues} />
      <Tabs defaultValue="data" keepMounted={false}>
        <Tabs.List grow>
          <Tabs.Tab value="data">{tabLabel('Arguments', 'arguments', args.length)}</Tabs.Tab>
          <Tabs.Tab value="variables">{tabLabel('Variables', 'variables', variables.length)}</Tabs.Tab>
          <Tabs.Tab value="general">General</Tabs.Tab>
        </Tabs.List>

        <Tabs.Panel value="data" pt="sm">
          <Text size="xs" c="dimmed" mb="xs">
            IN arguments are the workflow's inputs (read-only inside it). OUT arguments are its results, set on End.
          </Text>
          <ListEditor<Argument>
            items={args}
            onChange={(items) => onChange({ arguments: items })}
            create={() => ({ name: uniqueName('input', names), direction: 'IN', type: 'STRING', required: true })}
            addLabel="Add argument"
            readOnly={readOnly}
            empty="No arguments."
            render={(a, update) => (
              <>
                <Group grow gap="xs">
                  <TextInput label="Name" size="xs" value={a.name} readOnly={readOnly} onChange={(e) => update({ name: e.currentTarget.value })} />
                  <Select label="Direction" size="xs" data={['IN', 'OUT']} value={a.direction} allowDeselect={false} readOnly={readOnly} onChange={(v) => update({ direction: (v ?? 'IN') as 'IN' | 'OUT', defaultValue: undefined, constraint: undefined })} />
                  {typeSelect(a.type, (type) => update({ type, defaultValue: parseDefault(formatDefault(a.defaultValue, a.type), type) }))}
                </Group>
                <Checkbox size="xs" label="Required" checked={a.required} disabled={readOnly} onChange={(e) => update({ required: e.currentTarget.checked })} />
                {a.direction === 'IN' && (
                  <>
                    <DefaultValueInput arg={a} readOnly={readOnly} onChange={(defaultValue) => update({ defaultValue })} />
                    <ExpressionInput
                      label="Constraint"
                      description="Optional boolean expression on value, for example value > 0.0."
                      value={a.constraint ?? ''}
                      onChange={(constraint) => update({ constraint })}
                      expectedType="BOOLEAN"
                      readOnly={readOnly}
                    />
                  </>
                )}
                <TextInput label="Description" size="xs" value={a.description ?? ''} readOnly={readOnly} onChange={(e) => update({ description: e.currentTarget.value })} />
              </>
            )}
          />
        </Tabs.Panel>

        <Tabs.Panel value="variables" pt="sm">
          <Stack gap="md">
            <div>
              <Text size="sm" fw={600}>
                Variables
              </Text>
              <Text size="xs" c="dimmed" mb="xs">
                Working data, set with Assign. The initial value is an expression over the inputs and parameters.
              </Text>
              <ListEditor<Variable>
                items={variables}
                onChange={(items) => onChange({ variables: items })}
                create={() => ({ name: uniqueName('var', names), type: 'STRING', initialValue: '' })}
                addLabel="Add variable"
                readOnly={readOnly}
                empty="No variables."
                render={(v, update) => (
                  <>
                    <Group grow gap="xs">
                      <TextInput label="Name" size="xs" value={v.name} readOnly={readOnly} onChange={(e) => update({ name: e.currentTarget.value })} />
                      {typeSelect(v.type, (type) => update({ type }))}
                    </Group>
                    <ExpressionInput label="Initial value" placeholder="default for the type" value={v.initialValue ?? ''} onChange={(initialValue) => update({ initialValue })} expectedType={v.type} readOnly={readOnly} />
                  </>
                )}
              />
            </div>
            <div>
              <Text size="sm" fw={600}>
                Parameters
              </Text>
              <Text size="xs" c="dimmed" mb="xs">
                Values read from tenant configuration (per environment). Use them as params.name.
              </Text>
              <ListEditor<Parameter>
                items={parameters}
                onChange={(items) => onChange({ parameters: items })}
                create={() => ({ name: uniqueName('param', parameters.map((p) => p.name)), type: 'STRING', configKey: '' })}
                addLabel="Add parameter"
                readOnly={readOnly}
                empty="No parameters."
                render={(p, update) => (
                  <Group grow gap="xs">
                    <TextInput label="Name" size="xs" value={p.name} readOnly={readOnly} onChange={(e) => update({ name: e.currentTarget.value })} />
                    {typeSelect(p.type, (type) => update({ type }))}
                    <TextInput label="Configuration key" size="xs" value={p.configKey} readOnly={readOnly} onChange={(e) => update({ configKey: e.currentTarget.value })} />
                  </Group>
                )}
              />
            </div>
            <div>
              <Text size="sm" fw={600}>
                Credentials
              </Text>
              <Text size="xs" c="dimmed" mb="xs">
                Named references only. Secrets are bound per environment when the secret store arrives; they are never stored in the workflow.
              </Text>
              <ListEditor<Credential>
                items={credentials}
                onChange={(items) => onChange({ credentials: items })}
                create={() => ({ name: uniqueName('credential', credentials.map((c) => c.name)) })}
                addLabel="Add credential reference"
                readOnly={readOnly}
                empty="No credential references."
                render={(c, update) => (
                  <Group grow gap="xs">
                    <TextInput label="Name" size="xs" value={c.name} readOnly={readOnly} onChange={(e) => update({ name: e.currentTarget.value })} />
                    <TextInput label="Description" size="xs" value={c.description ?? ''} readOnly={readOnly} onChange={(e) => update({ description: e.currentTarget.value })} />
                  </Group>
                )}
              />
            </div>
          </Stack>
        </Tabs.Panel>

        <Tabs.Panel value="general" pt="sm">
          <Stack gap="sm">
            <Textarea label="Description" autosize minRows={2} value={definition.description ?? ''} readOnly={readOnly} onChange={(e) => onChange({ description: e.currentTarget.value })} />
            <NumberInput
              label="Workflow timeout (seconds)"
              description="An execution that takes longer is stopped. Debug runs stop after 10 seconds."
              value={definition.settings?.timeoutSeconds ?? ''}
              min={1}
              allowDecimal={false}
              readOnly={readOnly}
              onChange={(v) => onChange({ settings: { timeoutSeconds: typeof v === 'number' ? v : null } })}
            />
            {roles ? (
              <MultiSelect
                label="Roles that may run this workflow"
                description="Empty means anyone with the permission to run automations."
                data={roles}
                value={definition.permissions?.runnerRoleIds ?? []}
                readOnly={readOnly}
                onChange={(runnerRoleIds) => onChange({ permissions: { runnerRoleIds } })}
              />
            ) : (
              <Text size="xs" c="dimmed">
                Runner roles: {(definition.permissions?.runnerRoleIds ?? []).length || 'none'} (you cannot list roles).
              </Text>
            )}
            <Text size="xs" c="dimmed">
              Schema version {definition.schemaVersion}
            </Text>
          </Stack>
        </Tabs.Panel>
      </Tabs>
    </Stack>
  )
}

// ---------------------------------------------------------------------------------------------
// Problems
// ---------------------------------------------------------------------------------------------

export function ProblemsPanel({
  issues,
  nodeLabel,
  onSelect,
}: {
  issues: ValidationIssue[]
  nodeLabel: (id: string) => string
  onSelect: (nodeId: string | null) => void
}) {
  if (issues.length === 0) {
    return (
      <Text size="sm" c="dimmed" p="sm">
        No problems. The workflow is valid.
      </Text>
    )
  }
  return (
    <Table highlightOnHover verticalSpacing={4} fz="xs">
      <Table.Tbody>
        {issues.map((issue, index) => (
          <Table.Tr key={index} style={{ cursor: 'pointer' }} onClick={() => onSelect(issue.nodeId)}>
            <Table.Td w={24}>
              {issue.severity === 'ERROR' ? (
                <IconCircleX size={16} color="var(--mantine-color-red-6)" />
              ) : (
                <IconAlertTriangle size={16} color="var(--mantine-color-yellow-7)" />
              )}
            </Table.Td>
            <Table.Td>{issue.message}</Table.Td>
            <Table.Td w={180}>
              <UnstyledButton fz="xs" c="blue">
                {issue.nodeId ? nodeLabel(issue.nodeId) : 'Workflow properties'}
              </UnstyledButton>
            </Table.Td>
            <Table.Td w={160}>
              <Text size="xs" c="dimmed" ff="monospace">
                {issue.code}
              </Text>
            </Table.Td>
          </Table.Tr>
        ))}
      </Table.Tbody>
    </Table>
  )
}
