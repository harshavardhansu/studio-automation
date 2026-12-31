import { ActionIcon, Button, Code, Group, JsonInput, Modal, Select, Stack, Table, Text, TextInput } from '@mantine/core'
import { IconPencil, IconTrash } from '@tabler/icons-react'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { useApi } from '../api/client'
import { tenantApi, useAccess, useTenantId } from '../api/hooks'
import type { ConfigurationEntry, Environment } from '../api/types'
import { ButtonsHead, EmptyState, PageHeader, QueryState, WideTable } from '../components/common'
import { formatDateTime, useActionMutation } from '../components/helpers'
import { InputField } from '../components/InputFields'
import { asText } from '../components/inputs'
import { parseInput } from '../studio/model'

const KINDS = [
  { value: 'STRING', label: 'Text' },
  { value: 'NUMBER', label: 'Number' },
  { value: 'BOOLEAN', label: 'Yes or no' },
  { value: 'JSON', label: 'List or object (JSON)' },
] as const
type Kind = (typeof KINDS)[number]['value']
type Draft = { key: string; environmentId: string | null; kind: Kind; text: string; description: string; version: number | null }

const kindOf = (value: unknown): Kind => (typeof value === 'string' ? 'STRING' : typeof value === 'number' ? 'NUMBER' : typeof value === 'boolean' ? 'BOOLEAN' : 'JSON')

/** The value that was typed; none while the field is empty. */
function read(d: Draft): { value?: unknown; error?: string } {
  if (d.kind !== 'JSON') return parseInput(d.text, { type: d.kind })
  try {
    return { value: JSON.parse(d.text) }
  } catch {
    return { error: 'Enter valid JSON, for example [1, 2] or {"a": 1}.' }
  }
}

export function ConfigurationPage() {
  const tenantId = useTenantId()
  const api = useApi()
  const { permissions } = useAccess(tenantId)
  const canManage = permissions.can('config:manage')
  const [draft, setDraft] = useState<Draft | null>(null)

  const entries = useQuery({
    queryKey: ['tenant', tenantId, 'configuration'],
    queryFn: () => api.get<ConfigurationEntry[]>(tenantApi(tenantId, '/configuration')),
  })
  const environments = useQuery({
    queryKey: ['tenant', tenantId, 'environments'],
    queryFn: () => api.get<Environment[]>(tenantApi(tenantId, '/environments')),
    enabled: permissions.can('environment:read'),
  })
  const envName = (id: string | null) =>
    id === null ? 'Default (all environments)' : (environments.data?.find((e) => e.id === id)?.name ?? id)

  const typed = draft ? read(draft) : {}
  const save = useActionMutation({
    action: (d: Draft) =>
      api.put<ConfigurationEntry>(tenantApi(tenantId, '/configuration'), {
        key: d.key,
        environmentId: d.environmentId,
        value: read(d).value,
        description: d.description,
        version: d.version,
      }),
    invalidate: [['tenant', tenantId, 'configuration']],
    successMessage: (e) => `Saved ${e.key}`,
    onSuccess: () => setDraft(null),
  })
  const remove = useActionMutation({
    action: (e: ConfigurationEntry) => api.del(tenantApi(tenantId, `/configuration/${e.id}`)),
    invalidate: [['tenant', tenantId, 'configuration']],
    successMessage: 'Entry deleted',
  })

  return (
    <>
      <PageHeader
        title="Configuration"
        description="Values that workflows read by their name, such as an address or a limit. An environment can have its own. Never store secrets here."
        actions={
          canManage && (
            <Button onClick={() => setDraft({ key: '', environmentId: null, kind: 'STRING', text: '', description: '', version: null })}>New entry</Button>
          )
        }
      />
      <QueryState query={entries}>
        {(items) =>
          items.length === 0 ? (
            <EmptyState>No configuration entries.</EmptyState>
          ) : (
            <WideTable minWidth={800} striped>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Key</Table.Th>
                  <Table.Th>Scope</Table.Th>
                  <Table.Th>Value</Table.Th>
                  <Table.Th>Updated</Table.Th>
                  <ButtonsHead />
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {items.map((e) => (
                  <Table.Tr key={e.id}>
                    <Table.Td>
                      <Code>{e.key}</Code>
                      {e.description && (
                        <Text size="xs" c="dimmed">
                          {e.description}
                        </Text>
                      )}
                    </Table.Td>
                    <Table.Td>{envName(e.environmentId)}</Table.Td>
                    <Table.Td maw={320}>
                      <Text size="xs" ff="monospace" lineClamp={3}>
                        {asText(e.value)}
                      </Text>
                      <Text size="xs" c="dimmed">
                        {KINDS.find((k) => k.value === kindOf(e.value))!.label}
                      </Text>
                    </Table.Td>
                    <Table.Td>
                      <Text size="sm">{formatDateTime(e.updatedAt)}</Text>
                      <Text size="xs" c="dimmed">
                        {e.updatedByEmail}
                      </Text>
                    </Table.Td>
                    <Table.Td>
                      {canManage && (
                        <Group gap={4} justify="flex-end" wrap="nowrap">
                          <ActionIcon
                            variant="subtle"
                            aria-label={`Edit ${e.key}`}
                            onClick={() =>
                              setDraft({
                                key: e.key,
                                environmentId: e.environmentId,
                                kind: kindOf(e.value),
                                text: typeof e.value === 'object' ? JSON.stringify(e.value, null, 2) : asText(e.value),
                                description: e.description,
                                version: e.version,
                              })
                            }
                          >
                            <IconPencil size={16} />
                          </ActionIcon>
                          <ActionIcon
                            variant="subtle"
                            color="red"
                            aria-label={`Delete ${e.key}`}
                            onClick={() => {
                              if (window.confirm(`Delete ${e.key} (${envName(e.environmentId)})?`)) remove.mutate(e)
                            }}
                          >
                            <IconTrash size={16} />
                          </ActionIcon>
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
      <Modal opened={draft !== null} onClose={() => setDraft(null)} title={draft?.version === null ? 'New configuration entry' : 'Edit configuration entry'} size="lg">
        {draft && (
          <Stack>
            <TextInput
              label="Key"
              required
              disabled={draft.version !== null}
              placeholder="e.g. notifications.retention-days"
              value={draft.key}
              onChange={(e) => setDraft({ ...draft, key: e.currentTarget.value })}
            />
            <Select
              label="Scope"
              disabled={draft.version !== null}
              data={[
                { value: '', label: 'Default (all environments)' },
                ...(environments.data ?? []).map((env) => ({ value: env.id, label: `Override for ${env.name}` })),
              ]}
              value={draft.environmentId ?? ''}
              onChange={(value) => setDraft({ ...draft, environmentId: value || null })}
              allowDeselect={false}
            />
            <Select label="Kind of value" data={KINDS} value={draft.kind} onChange={(kind) => setDraft({ ...draft, kind: kind as Kind })} allowDeselect={false} />
            {draft.kind === 'JSON' ? (
              <JsonInput label="Value" required autosize minRows={3} value={draft.text} onChange={(text) => setDraft({ ...draft, text })} error={typed.error} />
            ) : (
              <InputField argument={{ name: 'Value', direction: 'IN', type: draft.kind, required: true }} text={draft.text} onChange={(text) => setDraft({ ...draft, text })} error={typed.error} />
            )}
            <TextInput label="Description" value={draft.description} onChange={(e) => setDraft({ ...draft, description: e.currentTarget.value })} />
            <Group justify="flex-end">
              <Button variant="default" onClick={() => setDraft(null)}>
                Cancel
              </Button>
              <Button loading={save.isPending} disabled={!draft.key.trim() || typed.value === undefined} onClick={() => save.mutate(draft)}>
                Save
              </Button>
            </Group>
          </Stack>
        )}
      </Modal>
    </>
  )
}
