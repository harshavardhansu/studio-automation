import { Anchor, Group, JsonInput, Select, Stack, Text, Textarea, TextInput } from '@mantine/core'
import type { Argument } from '../studio/types'
import { asText, needed, toEntries, type useInputs } from './inputs'

const FORM: Partial<Record<Argument['type'], string>> = {
  INTEGER: 'A whole number',
  NUMBER: 'A number, for example 1234.50',
  LIST: 'A list, for example ["a", "b"]',
  OBJECT: 'An object, for example {"name": "Anna"}',
}

/** One field per input of a workflow. */
export function InputFields({ state }: { state: ReturnType<typeof useInputs> }) {
  const { wanted, entries, setEntries, json, setJson, read, written, asked } = state
  if (wanted.length === 0 && json === null) {
    return (
      <Text size="sm" c="dimmed">
        This workflow takes no inputs.
      </Text>
    )
  }
  const change = () => {
    if (json === null) return setJson(JSON.stringify(read.inputs, null, 2))
    if (written.inputs) setEntries(toEntries(written.inputs))
    setJson(null)
  }
  return (
    <Stack gap="xs">
      <Group justify="space-between">
        <Text size="sm" fw={600}>
          Inputs
        </Text>
        <Anchor component="button" type="button" size="xs" onClick={change}>
          {json === null ? 'Write as JSON' : 'Back to the fields'}
        </Anchor>
      </Group>
      {json === null ? (
        wanted.map((a) => <InputField key={a.name} argument={a} text={entries[a.name] ?? ''} onChange={(text) => setEntries((all) => ({ ...all, [a.name]: text }))} error={read.wrong[a.name] ?? (asked && read.missing.includes(a.name) ? 'Please fill this in.' : undefined)} />)
      ) : (
        <JsonInput
          aria-label="Inputs as JSON"
          description={wanted.map((a) => `${a.name}: ${a.type}${needed(a) ? ' (required)' : ''}`).join(' · ')}
          value={json}
          onChange={setJson}
          autosize
          minRows={4}
          maxRows={16}
          error={written.error}
        />
      )}
    </Stack>
  )
}

/** The field for one input, made for its type. */
export function InputField({ argument: a, text, onChange: set, error }: { argument: Argument; text: string; onChange: (text: string) => void; error: string | undefined }) {
  const otherwise = a.defaultValue === undefined || a.defaultValue === null ? '' : `If left empty: ${asText(a.defaultValue)}`
  const shared = {
    label: a.name,
    description: [a.description, FORM[a.type], otherwise].filter(Boolean).join('. ') || undefined,
    required: needed(a),
    error,
  }
  if (a.type === 'BOOLEAN') {
    return <Select {...shared} data={[{ value: 'true', label: 'Yes' }, { value: 'false', label: 'No' }]} value={text || null} onChange={(v) => set(v ?? '')} clearable />
  }
  if (a.type === 'LIST' || a.type === 'OBJECT' || a.type === 'ANY') {
    return <Textarea {...shared} autosize minRows={2} maxRows={12} value={text} onChange={(e) => set(e.currentTarget.value)} styles={{ input: { fontFamily: 'var(--mantine-font-family-monospace)' } }} />
  }
  return <TextInput {...shared} inputMode={a.type === 'STRING' ? undefined : 'decimal'} value={text} onChange={(e) => set(e.currentTarget.value)} />
}
