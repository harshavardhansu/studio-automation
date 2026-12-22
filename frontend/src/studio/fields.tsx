import { ActionIcon, Button, Group, NumberInput, Select, Stack, Text, TextInput, Textarea } from '@mantine/core'
import { IconPlus, IconTrash } from '@tabler/icons-react'
import type { ReactNode } from 'react'
import { STEP_ACTIONS } from './model'
import { DATA_TYPES, type FieldSpec, type ValidationIssue, type WorkflowDefinition } from './types'

export type FieldContext = {
  definition: WorkflowDefinition
  readOnly: boolean
  roles: { value: string; label: string }[] | null
}

function issueText(issues: ValidationIssue[]): ReactNode {
  if (issues.length === 0) return undefined
  return issues.map((i) => i.message).join(' ')
}

/** A monospace input for a CEL expression, showing the type it must produce. */
export function ExpressionInput(props: {
  label?: string
  value: string
  onChange: (value: string) => void
  expectedType?: string | null
  placeholder?: string
  description?: ReactNode
  error?: ReactNode
  readOnly: boolean
  required?: boolean
  'aria-label'?: string
}) {
  return (
    <TextInput
      label={props.label}
      aria-label={props['aria-label']}
      value={props.value}
      onChange={(e) => props.onChange(e.currentTarget.value)}
      placeholder={props.placeholder ?? 'expression'}
      description={props.description}
      error={props.error}
      readOnly={props.readOnly}
      required={props.required}
      styles={{ input: { fontFamily: 'var(--mantine-font-family-monospace)' } }}
      rightSectionWidth={props.expectedType ? 72 : undefined}
      rightSection={
        props.expectedType ? (
          <Text size="xs" c="dimmed">
            {props.expectedType.toLowerCase()}
          </Text>
        ) : undefined
      }
      spellCheck={false}
      autoComplete="off"
    />
  )
}

function Rows<T>({
  items,
  onChange,
  empty,
  render,
  create,
  addLabel,
  readOnly,
}: {
  items: T[]
  onChange: (items: T[]) => void
  empty: T
  render: (item: T, update: (item: T) => void) => ReactNode
  create?: () => T
  addLabel: string
  readOnly: boolean
}) {
  return (
    <Stack gap={6}>
      {items.map((item, index) => (
        <Group key={index} gap={6} align="flex-start" wrap="nowrap">
          <div style={{ flex: 1, minWidth: 0 }}>
            {render(item, (next) => onChange(items.map((x, i) => (i === index ? next : x))))}
          </div>
          {!readOnly && (
            <ActionIcon
              variant="subtle"
              color="red"
              mt={4}
              aria-label="Remove"
              onClick={() => onChange(items.filter((_, i) => i !== index))}
            >
              <IconTrash size={16} />
            </ActionIcon>
          )}
        </Group>
      ))}
      {!readOnly && (
        <Button
          size="compact-xs"
          variant="light"
          leftSection={<IconPlus size={14} />}
          onClick={() => onChange([...items, create ? create() : empty])}
          style={{ alignSelf: 'flex-start' }}
        >
          {addLabel}
        </Button>
      )}
    </Stack>
  )
}

function asList(value: unknown): Record<string, unknown>[] {
  return Array.isArray(value) ? (value as Record<string, unknown>[]) : []
}

function asMapping(value: unknown): Record<string, string> {
  return value && typeof value === 'object' && !Array.isArray(value) ? (value as Record<string, string>) : {}
}

const VALUE_HINTS: Record<string, string> = {
  goto: "'https://…'",
  press: "'Enter' or 'Control+S'",
  window: "'window title'",
  upload: 'file content',
}

function str(value: unknown): string {
  return typeof value === 'string' ? value : value === undefined || value === null ? '' : String(value)
}

/** Renders the editor for one configuration field of an activity, according to its kind. */
export function FieldEditor({
  field,
  value,
  onChange,
  issues,
  ctx,
}: {
  field: FieldSpec
  value: unknown
  onChange: (value: unknown) => void
  issues: ValidationIssue[]
  ctx: FieldContext
}) {
  const { definition, readOnly } = ctx
  const error = issueText(issues)
  const description = field.help ?? undefined
  const variables = (definition.variables ?? []).map((v) => ({ value: v.name, label: `${v.name} (${v.type.toLowerCase()})` }))

  switch (field.kind) {
    case 'EXPRESSION':
      return (
        <ExpressionInput
          label={field.label}
          value={str(value)}
          onChange={(v) => onChange(v)}
          expectedType={field.expectedType}
          description={description}
          error={error}
          readOnly={readOnly}
          required={field.required}
        />
      )
    case 'TEXT':
    case 'IDENTIFIER':
      return (
        <TextInput
          label={field.label}
          value={str(value)}
          onChange={(e) => onChange(e.currentTarget.value)}
          description={description}
          error={error}
          readOnly={readOnly}
          required={field.required}
          spellCheck={false}
        />
      )
    case 'MULTILINE_TEXT':
      return (
        <Textarea
          label={field.label}
          value={str(value)}
          onChange={(e) => onChange(e.currentTarget.value)}
          description={description}
          error={error}
          readOnly={readOnly}
          autosize
          minRows={2}
        />
      )
    case 'INTEGER':
      return (
        <NumberInput
          label={field.label}
          value={typeof value === 'number' ? value : ''}
          onChange={(v) => onChange(typeof v === 'number' ? v : undefined)}
          allowDecimal={false}
          description={description}
          error={error}
          readOnly={readOnly}
          required={field.required}
        />
      )
    case 'SELECT':
    case 'DATA_TYPE':
      return (
        <Select
          label={field.label}
          data={field.options ?? DATA_TYPES}
          value={str(value) || str(field.defaultValue) || null}
          onChange={(v) => onChange(v ?? undefined)}
          description={description}
          error={error}
          readOnly={readOnly}
          allowDeselect={false}
        />
      )
    case 'VARIABLE_REF':
      return (
        <Select
          label={field.label}
          data={variables}
          value={str(value) || null}
          onChange={(v) => onChange(v ?? undefined)}
          description={description ?? (variables.length === 0 ? 'Declare a variable in the workflow properties first.' : undefined)}
          error={error}
          readOnly={readOnly}
          clearable={!field.required}
          required={field.required}
        />
      )
    case 'CREDENTIAL_REF':
      return (
        <Select
          label={field.label}
          data={(definition.credentials ?? []).map((c) => c.name)}
          value={str(value) || null}
          onChange={(v) => onChange(v ?? undefined)}
          description={description}
          error={error}
          readOnly={readOnly}
          clearable
        />
      )
    case 'ROLE_REF':
      return ctx.roles ? (
        <Select
          label={field.label}
          data={ctx.roles}
          value={str(value) || null}
          onChange={(v) => onChange(v ?? undefined)}
          description={description}
          error={error}
          readOnly={readOnly}
          required={field.required}
          searchable
        />
      ) : (
        <TextInput
          label={field.label}
          value={str(value)}
          onChange={(e) => onChange(e.currentTarget.value)}
          description="Role id (you cannot list roles; ask an administrator for the id)."
          error={error}
          readOnly={readOnly}
          required={field.required}
        />
      )
    case 'ASSIGNMENTS':
      return (
        <Stack gap={4}>
          <Text size="sm" fw={500}>
            {field.label}
          </Text>
          {description && (
            <Text size="xs" c="dimmed">
              {description}
            </Text>
          )}
          <Rows
            items={asList(value)}
            onChange={onChange}
            empty={{ variable: '', value: '' }}
            addLabel="Add assignment"
            readOnly={readOnly}
            render={(item, update) => (
              <Group gap={6} wrap="nowrap" align="flex-start">
                <Select
                  aria-label="Variable"
                  placeholder="variable"
                  data={variables}
                  value={str(item.variable) || null}
                  onChange={(v) => update({ ...item, variable: v ?? '' })}
                  readOnly={readOnly}
                  w={130}
                />
                <Text mt={6}>=</Text>
                <div style={{ flex: 1 }}>
                  <ExpressionInput aria-label="Value" value={str(item.value)} onChange={(v) => update({ ...item, value: v })} readOnly={readOnly} />
                </div>
              </Group>
            )}
          />
          {error && (
            <Text size="xs" c="red">
              {error}
            </Text>
          )}
        </Stack>
      )
    case 'CASES':
      return (
        <Stack gap={4}>
          <Text size="sm" fw={500}>
            {field.label}
          </Text>
          {description && (
            <Text size="xs" c="dimmed">
              {description}
            </Text>
          )}
          <Rows
            items={asList(value)}
            onChange={onChange}
            empty={{ port: '', match: '' }}
            create={() => ({ port: `case${asList(value).length + 1}`, match: '' })}
            addLabel="Add case"
            readOnly={readOnly}
            render={(item, update) => (
              <Group gap={6} wrap="nowrap">
                <TextInput aria-label="Output name" placeholder="output" value={str(item.port)} onChange={(e) => update({ ...item, port: e.currentTarget.value })} readOnly={readOnly} w={110} />
                <div style={{ flex: 1 }}>
                  <ExpressionInput aria-label="Match" placeholder="match expression" value={str(item.match)} onChange={(v) => update({ ...item, match: v })} readOnly={readOnly} />
                </div>
              </Group>
            )}
          />
          {error && (
            <Text size="xs" c="red">
              {error}
            </Text>
          )}
        </Stack>
      )
    case 'HEADERS':
      return (
        <Stack gap={4}>
          <Text size="sm" fw={500}>
            {field.label}
          </Text>
          <Rows
            items={asList(value)}
            onChange={(items) => onChange(items.length ? items : undefined)}
            empty={{ name: '', value: '' }}
            addLabel="Add header"
            readOnly={readOnly}
            render={(item, update) => (
              <Group gap={6} wrap="nowrap">
                <TextInput aria-label="Header name" placeholder="Name" value={str(item.name)} onChange={(e) => update({ ...item, name: e.currentTarget.value })} readOnly={readOnly} w={120} />
                <div style={{ flex: 1 }}>
                  <ExpressionInput aria-label="Header value" value={str(item.value)} onChange={(v) => update({ ...item, value: v })} readOnly={readOnly} />
                </div>
              </Group>
            )}
          />
          {error && (
            <Text size="xs" c="red">
              {error}
            </Text>
          )}
        </Stack>
      )
    case 'BROWSER_STEPS':
    case 'DESKTOP_STEPS': {
      const actions = STEP_ACTIONS[field.kind]
      return (
        <Stack gap={4}>
          <Text size="sm" fw={500}>
            {field.label}
          </Text>
          {description && (
            <Text size="xs" c="dimmed">
              {description}
            </Text>
          )}
          <Rows
            items={asList(value)}
            onChange={onChange}
            empty={{ action: 'click', selector: '' }}
            addLabel="Add step"
            readOnly={readOnly}
            render={(item, update) => {
              const action = str(item.action) || 'click'
              const needs = actions[action] ?? { selector: true }
              return (
                <Stack gap={4} style={{ flex: 1 }}>
                  <Group gap={6} wrap="nowrap">
                    <Select
                      aria-label="Action"
                      data={Object.keys(actions)}
                      value={action}
                      onChange={(v) => update({ action: v ?? 'click', selector: item.selector, value: item.value, name: item.name })}
                      readOnly={readOnly}
                      allowDeselect={false}
                      w={130}
                    />
                    {needs.selector && (
                      <TextInput
                        aria-label="Selector"
                        placeholder={field.kind === 'DESKTOP_STEPS' ? 'id=txtName or name=Save' : '#id, text=Submit, role=button'}
                        value={str(item.selector)}
                        onChange={(e) => update({ ...item, selector: e.currentTarget.value })}
                        readOnly={readOnly}
                        style={{ flex: 1 }}
                        styles={{ input: { fontFamily: 'var(--mantine-font-family-monospace)' } }}
                      />
                    )}
                    {needs.name === 'secret' && (
                      <Select
                        aria-label="Credential part"
                        placeholder="part"
                        data={['username', 'password', 'token', 'key']}
                        value={str(item.name) || null}
                        onChange={(v) => update({ ...item, name: v ?? '' })}
                        readOnly={readOnly}
                        w={120}
                      />
                    )}
                    {needs.name && needs.name !== 'secret' && (
                      <TextInput
                        aria-label="Name"
                        placeholder={needs.name === 'file' ? 'file.csv' : 'name'}
                        value={str(item.name)}
                        onChange={(e) => update({ ...item, name: e.currentTarget.value })}
                        readOnly={readOnly}
                        w={110}
                      />
                    )}
                  </Group>
                  {needs.value && (
                    <ExpressionInput
                      aria-label="Value"
                      placeholder={VALUE_HINTS[action] ?? 'value expression'}
                      value={str(item.value)}
                      onChange={(v) => update({ ...item, value: v })}
                      expectedType="STRING"
                      readOnly={readOnly}
                    />
                  )}
                </Stack>
              )
            }}
          />
          {error && (
            <Text size="xs" c="red">
              {error}
            </Text>
          )}
        </Stack>
      )
    }
    case 'OUTPUT_MAPPINGS': {
      const outputs = asMapping(value)
      const outArgs = (definition.arguments ?? []).filter((a) => a.direction === 'OUT')
      return (
        <Stack gap={6}>
          <Text size="sm" fw={500}>
            {field.label}
          </Text>
          {outArgs.length === 0 ? (
            <Text size="xs" c="dimmed">
              The workflow has no OUT arguments. Add them in the workflow properties to return values.
            </Text>
          ) : (
            outArgs.map((arg) => (
              <ExpressionInput
                key={arg.name}
                label={`${arg.name}${arg.required ? '' : ' (optional)'}`}
                value={str(outputs[arg.name])}
                expectedType={arg.type}
                onChange={(v) => {
                  const next = { ...outputs }
                  if (v === '') delete next[arg.name]
                  else next[arg.name] = v
                  onChange(next)
                }}
                readOnly={readOnly}
              />
            ))
          )}
          {error && (
            <Text size="xs" c="red">
              {error}
            </Text>
          )}
        </Stack>
      )
    }
    default:
      // AUTOMATION_REF, INPUT_MAPPINGS and RESULT_MAPPINGS are edited together by SubWorkflowFields.
      return null
  }
}

/** Key/value rows for mappings whose keys come from another workflow's contract. */
export function MappingRows({
  label,
  keys,
  value,
  onChange,
  renderValue,
  readOnly,
  emptyText,
}: {
  label: string
  keys: { name: string; hint: string }[]
  value: Record<string, string>
  onChange: (value: Record<string, string> | undefined) => void
  renderValue: (key: string, current: string, set: (v: string) => void) => ReactNode
  readOnly: boolean
  emptyText: string
}) {
  const set = (key: string, v: string) => {
    const next = { ...value }
    if (v === '') delete next[key]
    else next[key] = v
    onChange(Object.keys(next).length ? next : undefined)
  }
  const unknown = Object.keys(value).filter((k) => !keys.some((x) => x.name === k))
  return (
    <Stack gap={6}>
      <Text size="sm" fw={500}>
        {label}
      </Text>
      {keys.length === 0 && (
        <Text size="xs" c="dimmed">
          {emptyText}
        </Text>
      )}
      {keys.map((k) => (
        <Group key={k.name} gap={6} wrap="nowrap" align="center">
          <Text size="xs" w={110} truncate="end" title={`${k.name} (${k.hint})`}>
            {k.name}
            <Text span size="xs" c="dimmed">
              {' '}
              {k.hint}
            </Text>
          </Text>
          <div style={{ flex: 1 }}>{renderValue(k.name, value[k.name] ?? '', (v) => set(k.name, v))}</div>
        </Group>
      ))}
      {unknown.map((k) => (
        <Group key={k} gap={6} wrap="nowrap">
          <Text size="xs" c="red" style={{ flex: 1 }}>
            {k}: not part of the selected version
          </Text>
          {!readOnly && (
            <ActionIcon variant="subtle" color="red" aria-label={`Remove ${k}`} onClick={() => set(k, '')}>
              <IconTrash size={16} />
            </ActionIcon>
          )}
        </Group>
      ))}
    </Stack>
  )
}
