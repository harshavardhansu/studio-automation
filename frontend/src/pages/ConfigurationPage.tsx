import { ActionIcon, Button, Code, Group, JsonInput, Modal, Select, Stack, Table, Text, TextInput } from '@mantine/core'
import { IconPencil, IconTrash } from '@tabler/icons-react'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { useApi } from '../api/client'
import { tenantApi, useAccess, useTenantId } from '../api/hooks'
import type { ConfigurationEntry, Environment } from '../api/types'
import { EmptyState, PageHeader, QueryState } from '../components/common'
import { formatDateTime, useActionMutation } from '../components/helpers'

type Draft = { key: string; environmentId: string | null; value: string; description: string; version: number | null }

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

  let parsed: { ok: true; value: unknown } | { ok: false } = { ok: false }
  if (draft) {
    try {
      parsed = { ok: true, value: JSON.parse(draft.value) }
    } catch {
      parsed = { ok: false }
    }
  }
  const save = useActionMutation({
    action: (d: Draft) =>
      api.put<ConfigurationEntry>(tenantApi(tenantId, '/configuration'), {
        key: d.key,
        environmentId: d.environmentId,
        value: JSON.parse(d.value),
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
        description="Tenant settings as JSON values, with optional per-environment overrides. Never store secrets here."
        actions={
          canManage && (
            <Button onClick={() => setDraft({ key: '', environmentId: null, value: '""', description: '', version: null })}>New entry</Button>
          )
        }
      />
      <QueryState query={entries}>
        {(items) =>
          items.length === 0 ? (
            <EmptyState>No configuration entries.</EmptyState>
          ) : (
            <Table.ScrollContainer minWidth={800}>
              <Table striped>
                <Table.Thead>
                  <Table.Tr>
                    <Table.Th>Key</Table.Th>
                    <Table.Th>Scope</Table.Th>
                    <Table.Th>Value</Table.Th>
                    <Table.Th>Updated</Table.Th>
                    <Table.Th />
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
                          {JSON.stringify(e.value)}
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
                                  value: JSON.stringify(e.value, null, 2),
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
              </Table>
            </Table.ScrollContainer>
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
            <JsonInput
              label="Value (JSON)"
              required
              autosize
              minRows={3}
              formatOnBlur
              value={draft.value}
              onChange={(value) => setDraft({ ...draft, value })}
              error={parsed.ok ? undefined : 'Enter valid JSON, e.g. 30, "text", true or {"a": 1}'}
            />
            <TextInput label="Description" value={draft.description} onChange={(e) => setDraft({ ...draft, description: e.currentTarget.value })} />
            <Group justify="flex-end">
              <Button variant="default" onClick={() => setDraft(null)}>
                Cancel
              </Button>
              <Button loading={save.isPending} disabled={!draft.key.trim() || !parsed.ok} onClick={() => save.mutate(draft)}>
                Save
              </Button>
            </Group>
          </Stack>
        )}
      </Modal>
    </>
  )
}
