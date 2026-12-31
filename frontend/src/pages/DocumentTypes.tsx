import { ActionIcon, Alert, Button, Card, Checkbox, Code, Group, Modal, NumberInput, Select, SimpleGrid, Stack, Table, TagsInput, Text, TextInput, Tooltip } from '@mantine/core'
import { IconChartBar, IconPencil, IconPlus, IconTrash } from '@tabler/icons-react'
import { useQuery } from '@tanstack/react-query'
import { useState, type ReactNode } from 'react'
import { useApi } from '../api/client'
import { tenantApi, useAccess, useTenantId } from '../api/hooks'
import type { Connection, DocumentType, DocumentTypeAccuracy, DocumentTypeDefinition, ValueType } from '../api/types'
import { ButtonsHead, EmptyState, QueryState, WideTable } from '../components/common'
import { formatDateTime, many, useActionMutation } from '../components/helpers'
import { asKey, asName, following } from '../components/suggest'

const TYPES: { value: ValueType; label: string }[] = [
  { value: 'STRING', label: 'Text' },
  { value: 'NUMBER', label: 'Number' },
  { value: 'DATE', label: 'Date' },
]

const EMPTY: DocumentTypeDefinition = {
  keywords: [],
  decimalSeparator: '.',
  dateOrder: 'DMY',
  fields: [{ name: 'number', label: 'Number', type: 'STRING', required: true, captions: ['Number'], pattern: '', description: '' }],
  tables: [],
  rules: [],
  aiConnection: '',
  acceptAt: 0.8,
}

type Form = {
  id: string | null
  key: string
  name: string
  version: number
  definition: DocumentTypeDefinition
  /** Technical names that were saved: workflows may use them. */
  kept: string[]
}

const namesIn = (d: DocumentTypeDefinition) => [...d.fields, ...d.tables, ...d.tables.flatMap((t) => t.columns)].map((x) => x.name)

function Section({ title, help, add, addLabel, children }: { title: string; help: string; add: () => void; addLabel: string; children: ReactNode }) {
  return (
    <Stack gap="xs">
      <div>
        <Text fw={600}>{title}</Text>
        <Text size="xs" c="dimmed">
          {help}
        </Text>
      </div>
      {children}
      <Button size="xs" variant="light" leftSection={<IconPlus size={14} />} onClick={add} style={{ alignSelf: 'flex-start' }}>
        {addLabel}
      </Button>
    </Stack>
  )
}

function Remove({ onClick, what }: { onClick: () => void; what: string }) {
  return (
    <ActionIcon variant="subtle" color="red" aria-label={`Remove ${what}`} onClick={onClick}>
      <IconTrash size={16} />
    </ActionIcon>
  )
}

/** A list with one item replaced, or removed when the new one is undefined. */
function put<T>(items: T[], index: number, item: T | undefined): T[] {
  return item === undefined ? items.filter((_, i) => i !== index) : items.map((x, i) => (i === index ? item : x))
}

function Editor({ form, setForm, connections }: { form: Form; setForm: (f: Form) => void; connections: string[] }) {
  const d = form.definition
  const change = (patch: Partial<DocumentTypeDefinition>) => setForm({ ...form, definition: { ...d, ...patch } })
  return (
    <Stack gap="lg">
      <SimpleGrid cols={2}>
        <TextInput label="Name" required value={form.name} onChange={(e) => setForm({ ...form, name: e.currentTarget.value, key: form.id ? form.key : following(form.key, form.name, e.currentTarget.value, asKey) })} />
        <TextInput label="Key" required disabled={!!form.id} description="Workflows use it. Small letters, digits and '-'." value={form.key} onChange={(e) => setForm({ ...form, key: e.currentTarget.value })} />
        <Select label="Decimal separator" data={[{ value: '.', label: '1,234.56' }, { value: ',', label: '1.234,56' }]} value={d.decimalSeparator} onChange={(v) => change({ decimalSeparator: (v ?? '.') as '.' | ',' })} allowDeselect={false} />
        <Select label="Order of dates" data={[{ value: 'DMY', label: '31.12.2026' }, { value: 'MDY', label: '12/31/2026' }, { value: 'YMD', label: '2026-12-31' }]} value={d.dateOrder} onChange={(v) => change({ dateOrder: (v ?? 'DMY') as DocumentTypeDefinition['dateOrder'] })} allowDeselect={false} />
      </SimpleGrid>
      <TagsInput label="Words that identify this type" description="A document is recognized when at least half of them occur, clearly more than for other types." value={d.keywords} onChange={(keywords) => change({ keywords })} placeholder="Type a word or phrase and press Enter" />
      <Section title="Fields" help="A value is searched beside and below its captions. A pattern narrows it down, or finds it without a caption." addLabel="Add field" add={() => change({ fields: [...d.fields, { name: `field${d.fields.length + 1}`, label: '', type: 'STRING', required: false, captions: [], pattern: '', description: '' }] })}>
        {d.fields.map((f, i) => {
          const set = (patch: Partial<typeof f>) => change({ fields: put(d.fields, i, { ...f, ...patch }) })
          return (
            <Card key={i} withBorder padding="sm">
              <Group align="flex-end" wrap="nowrap">
                <TextInput
                  label="Label"
                  required
                  value={f.label}
                  onChange={(e) => set({ label: e.currentTarget.value, name: following(f.name, f.label, e.currentTarget.value, asName, form.kept) })}
                  onBlur={() => f.captions.length === 0 && f.label.trim() && set({ captions: [f.label.trim()] })}
                  style={{ flex: 2 }}
                />
                <TextInput label="Name" required value={f.name} onChange={(e) => set({ name: e.currentTarget.value })} style={{ flex: 2 }} />
                <Select label="Type" data={TYPES} value={f.type} onChange={(v) => set({ type: (v ?? 'STRING') as ValueType })} allowDeselect={false} w={110} />
                <Checkbox label="Required" checked={f.required} onChange={(e) => set({ required: e.currentTarget.checked })} mb={8} />
                <Remove what={f.label || f.name} onClick={() => change({ fields: put(d.fields, i, undefined) })} />
              </Group>
              <Group align="flex-start" grow mt="xs">
                <TagsInput label="Captions" value={f.captions} onChange={(captions) => set({ captions })} placeholder="Invoice number" />
                <TextInput label="Pattern (regular expression)" value={f.pattern} onChange={(e) => set({ pattern: e.currentTarget.value })} placeholder="[A-Z]{2}-\d+" spellCheck={false} styles={{ input: { fontFamily: 'var(--mantine-font-family-monospace)' } }} />
                <TextInput label="Meaning, for the language model" value={f.description} onChange={(e) => set({ description: e.currentTarget.value })} />
              </Group>
            </Card>
          )
        })}
      </Section>
      <Section title="Tables" help="The headings have to stand in one line. The rows end before a line with one of the end words." addLabel="Add table" add={() => change({ tables: [...d.tables, { name: `table${d.tables.length + 1}`, label: '', required: false, columns: [{ name: 'text', heading: 'Description', type: 'STRING' }], until: ['Total'] }] })}>
        {d.tables.map((t, i) => {
          const set = (patch: Partial<typeof t>) => change({ tables: put(d.tables, i, { ...t, ...patch }) })
          return (
            <Card key={i} withBorder padding="sm">
              <Stack gap="xs">
                <Group align="flex-end" wrap="nowrap">
                  <TextInput label="Label" required value={t.label} onChange={(e) => set({ label: e.currentTarget.value, name: following(t.name, t.label, e.currentTarget.value, asName, form.kept) })} style={{ flex: 1 }} />
                  <TextInput label="Name" required value={t.name} onChange={(e) => set({ name: e.currentTarget.value })} style={{ flex: 1 }} />
                  <Checkbox label="Required" checked={t.required} onChange={(e) => set({ required: e.currentTarget.checked })} mb={8} />
                  <Remove what={t.label || t.name} onClick={() => change({ tables: put(d.tables, i, undefined) })} />
                </Group>
                <TagsInput label="End words" value={t.until} onChange={(until) => set({ until })} />
                <Text size="sm" fw={500}>
                  Columns, from left to right
                </Text>
                {t.columns.map((c, j) => {
                  const setColumn = (patch: Partial<typeof c>) => set({ columns: put(t.columns, j, { ...c, ...patch }) })
                  return (
                    <Group key={j} wrap="nowrap">
                      <TextInput aria-label="Heading" placeholder="Heading in the document" value={c.heading} onChange={(e) => setColumn({ heading: e.currentTarget.value, name: following(c.name, c.heading, e.currentTarget.value, asName, form.kept) })} style={{ flex: 1 }} />
                      <TextInput aria-label="Name" placeholder="name" value={c.name} onChange={(e) => setColumn({ name: e.currentTarget.value })} style={{ flex: 1 }} />
                      <Select aria-label="Type" data={TYPES} value={c.type} onChange={(v) => setColumn({ type: (v ?? 'STRING') as ValueType })} allowDeselect={false} w={110} />
                      <Remove what={c.heading || c.name} onClick={() => set({ columns: put(t.columns, j, undefined) })} />
                    </Group>
                  )
                })}
                <Button size="compact-xs" variant="light" style={{ alignSelf: 'flex-start' }} onClick={() => set({ columns: [...t.columns, { name: `column${t.columns.length + 1}`, heading: '', type: 'STRING' }] })}>
                  Add column
                </Button>
              </Stack>
            </Card>
          )
        })}
      </Section>
      <Section title="Rules" help="Conditions that must be true, over fields, tables and the expected values (reference). For example: fields.net <= fields.total" addLabel="Add rule" add={() => change({ rules: [...d.rules, { check: '', message: '' }] })}>
        {d.rules.map((r, i) => {
          const set = (patch: Partial<typeof r>) => change({ rules: put(d.rules, i, { ...r, ...patch }) })
          return (
            <Group key={i} wrap="nowrap">
              <TextInput aria-label="Condition" placeholder="fields.net <= fields.total" value={r.check} onChange={(e) => set({ check: e.currentTarget.value })} style={{ flex: 1 }} spellCheck={false} styles={{ input: { fontFamily: 'var(--mantine-font-family-monospace)' } }} />
              <TextInput aria-label="Message" placeholder="The net amount is above the total." value={r.message} onChange={(e) => set({ message: e.currentTarget.value })} style={{ flex: 1 }} />
              <Remove what="rule" onClick={() => change({ rules: put(d.rules, i, undefined) })} />
            </Group>
          )
        })}
      </Section>
      <SimpleGrid cols={2}>
        <NumberInput label="Accept without a person from" description="Confidence from 0 to 1. It says how a value was found, not how likely it is to be right." min={0} max={1} step={0.05} decimalScale={2} value={d.acceptAt} onChange={(v) => change({ acceptAt: typeof v === 'number' ? v : 0.8 })} />
        <Select label="Language model for missing values" description="The document's text is sent to this model when a required value is missing or uncertain." placeholder="None" clearable data={d.aiConnection && !connections.includes(d.aiConnection) ? [...connections, d.aiConnection] : connections} value={d.aiConnection || null} onChange={(v) => change({ aiConnection: v ?? '' })} />
      </SimpleGrid>
    </Stack>
  )
}

function Accuracy({ type, onClose }: { type: DocumentType | null; onClose: () => void }) {
  const tenantId = useTenantId()
  const api = useApi()
  const accuracy = useQuery({
    queryKey: ['tenant', tenantId, 'document-types', type?.id, 'accuracy'],
    queryFn: () => api.get<DocumentTypeAccuracy>(tenantApi(tenantId, `/document-types/${type!.id}/accuracy`)),
    enabled: !!type,
  })
  return (
    <Modal opened={!!type} onClose={onClose} title={`How well ${type?.name ?? ''} is read`} size="lg">
      <QueryState query={accuracy}>
        {(a) => (
          <Stack>
            <Text size="sm">
              Measured on {many(a.checked, 'document')} that a person checked and accepted. {a.acceptedWithoutReview} more were accepted without a person; nothing is known about how
              well those were read.
            </Text>
            {a.checked > 0 && (
              <WideTable>
                <Table.Thead>
                  <Table.Tr>
                    <Table.Th>Field</Table.Th>
                    <Table.Th>Left as read</Table.Th>
                  </Table.Tr>
                </Table.Thead>
                <Table.Tbody>
                  {a.fields.map((f) => (
                    <Table.Tr key={f.name}>
                      <Table.Td>{type?.definition.fields.find((x) => x.name === f.name)?.label ?? f.name}</Table.Td>
                      <Table.Td>
                        {f.checked ? `${f.unchanged} of ${f.checked} (${Math.round((100 * f.unchanged) / f.checked)} %)` : '—'}
                      </Table.Td>
                    </Table.Tr>
                  ))}
                </Table.Tbody>
              </WideTable>
            )}
          </Stack>
        )}
      </QueryState>
    </Modal>
  )
}

export function DocumentTypes() {
  const tenantId = useTenantId()
  const api = useApi()
  const { permissions } = useAccess(tenantId)
  const canDesign = permissions.can('document:design')
  const [form, setForm] = useState<Form | null>(null)
  const [measured, setMeasured] = useState<DocumentType | null>(null)
  const key = ['tenant', tenantId, 'document-types']
  const types = useQuery({ queryKey: key, queryFn: () => api.get<DocumentType[]>(tenantApi(tenantId, '/document-types')) })
  const connections = useQuery({
    queryKey: ['tenant', tenantId, 'connections'],
    queryFn: () => api.get<Connection[]>(tenantApi(tenantId, '/connections')),
    enabled: permissions.can('connection:read'),
  })
  const save = useActionMutation({
    action: (f: Form) => {
      const kind = { key: f.key.trim(), name: f.name.trim(), definition: f.definition }
      return f.id
        ? api.patch<DocumentType>(tenantApi(tenantId, `/document-types/${f.id}`), { kind, version: f.version })
        : api.post<DocumentType>(tenantApi(tenantId, '/document-types'), kind)
    },
    invalidate: [key],
    successMessage: (t) => `Saved ${t.name}`,
    onSuccess: () => setForm(null),
  })
  const remove = useActionMutation({
    action: (t: DocumentType) => api.del(tenantApi(tenantId, `/document-types/${t.id}`)),
    invalidate: [key],
    successMessage: 'Document type deleted',
  })
  return (
    <>
      <Group justify="space-between" mb="md">
        <Text size="sm" c="dimmed">
          What to look for in each kind of document, and when a person has to check it.
        </Text>
        {canDesign && <Button size="sm" variant="light" onClick={() => setForm({ id: null, key: '', name: '', version: 0, definition: EMPTY, kept: [] })}>New document type</Button>}
      </Group>
      <QueryState query={types}>
        {(items) =>
          items.length === 0 ? (
            <EmptyState>No document types yet.</EmptyState>
          ) : (
            <WideTable striped>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Name</Table.Th>
                  <Table.Th>Key</Table.Th>
                  <Table.Th>Reads</Table.Th>
                  <Table.Th>Changed</Table.Th>
                  <ButtonsHead />
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {items.map((t) => (
                  <Table.Tr key={t.id}>
                    <Table.Td>{t.name}</Table.Td>
                    <Table.Td>
                      <Code>{t.key}</Code>
                    </Table.Td>
                    <Table.Td>
                      <Text size="sm">
                        {[...t.definition.fields, ...t.definition.tables].map((f) => f.label).join(', ')}
                      </Text>
                      <Text size="xs" c="dimmed">
                        {many(t.definition.rules.length, 'rule')}{t.definition.aiConnection && ` · asks ${t.definition.aiConnection} for missing values`}
                      </Text>
                    </Table.Td>
                    <Table.Td>
                      <Text size="sm">{formatDateTime(t.updatedAt)}</Text>
                      <Text size="xs" c="dimmed">
                        version {t.version}
                      </Text>
                    </Table.Td>
                    <Table.Td>
                      {canDesign && (
                        <Group gap={4} justify="flex-end" wrap="nowrap">
                          <Tooltip label="How well it is read">
                            <ActionIcon variant="subtle" aria-label={`Accuracy of ${t.name}`} onClick={() => setMeasured(t)}>
                              <IconChartBar size={16} />
                            </ActionIcon>
                          </Tooltip>
                          <Tooltip label="Edit">
                            <ActionIcon variant="subtle" aria-label={`Edit ${t.name}`} onClick={() => setForm({ id: t.id, key: t.key, name: t.name, version: t.version, definition: t.definition, kept: namesIn(t.definition) })}>
                              <IconPencil size={16} />
                            </ActionIcon>
                          </Tooltip>
                          <Tooltip label="Delete">
                            <ActionIcon variant="subtle" color="red" aria-label={`Delete ${t.name}`} onClick={() => window.confirm(`Delete ${t.name}? Workflows that use it will stop working.`) && remove.mutate(t)}>
                              <IconTrash size={16} />
                            </ActionIcon>
                          </Tooltip>
                        </Group>
                      )}
                    </Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </WideTable>
          )
        }
      </QueryState>
      <Accuracy type={measured} onClose={() => setMeasured(null)} />
      <Modal opened={form !== null} onClose={() => setForm(null)} title={form?.id ? 'Edit document type' : 'New document type'} size="80rem" closeOnClickOutside={false}>
        {form && (
          <Stack>
            <Editor form={form} setForm={setForm} connections={(connections.data ?? []).filter((c) => c.connector === 'ai').map((c) => c.name)} />
            {form.id && (
              <Alert color="gray" variant="light">
                Running workflows keep the version they started with.
              </Alert>
            )}
            <Group justify="flex-end">
              <Button variant="default" onClick={() => setForm(null)}>
                Cancel
              </Button>
              <Button loading={save.isPending} disabled={!form.key.trim() || !form.name.trim()} onClick={() => save.mutate(form)}>
                Save
              </Button>
            </Group>
          </Stack>
        )}
      </Modal>
    </>
  )
}
