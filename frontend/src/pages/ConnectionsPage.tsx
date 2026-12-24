import {
  ActionIcon,
  Alert,
  Button,
  Code,
  Group,
  Modal,
  NumberInput,
  Select,
  Stack,
  Switch,
  Table,
  Text,
  Textarea,
  TextInput,
  Tooltip,
} from '@mantine/core'
import { IconHistory, IconPencil, IconPlugConnected, IconTrash } from '@tabler/icons-react'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { useApi } from '../api/client'
import { cleanConfig, missingSettings } from '../api/connectors'
import { tenantApi, useAccess, useTenantId } from '../api/hooks'
import type { Connection, ConnectionCheck, Connector, ConnectorParameter, Credential, CredentialType, Environment } from '../api/types'
import { EmptyState, PageHeader, QueryState, StatusBadge } from '../components/common'
import { formatDateTime, useActionMutation } from '../components/helpers'

const CREDENTIAL_TYPES: Record<CredentialType, string> = {
  BEARER_TOKEN: 'bearer token',
  API_KEY: 'API key',
  BASIC: 'user name and password',
  SSH_KEY: 'user name and SSH key',
  OAUTH2_SECRET: 'OAuth2 app with a client secret',
  OAUTH2_CERTIFICATE: 'OAuth2 app with a certificate',
}

type Form = {
  existing: Connection | null
  name: string
  connector: string
  environmentId: string | null
  description: string
  config: Record<string, unknown>
  credentialId: string | null
  pool: string
  operationsPerMinute: number | null
  checkIntervalMinutes: number | null
  enabled: boolean
}

function SettingInput({ parameter: p, value, onChange }: { parameter: ConnectorParameter; value: unknown; onChange: (v: unknown) => void }) {
  // A setting with a default may stay empty; the default is shown instead.
  const usual = p.default === undefined ? undefined : String(p.default)
  const common = { label: p.label, description: p.help, required: p.required && usual === undefined, placeholder: usual }
  const text = typeof value === 'string' ? value : ''
  if (p.options) {
    return (
      <Select {...common} data={p.options} value={text || String(p.default ?? '') || null} onChange={(v) => onChange(v ?? undefined)} allowDeselect={false} />
    )
  }
  if (p.type === 'INTEGER') {
    return (
      <NumberInput
        {...common}
        value={typeof value === 'number' ? value : ''}
        onChange={(v) => onChange(typeof v === 'number' ? v : undefined)}
        min={p.min}
        max={p.max}
        allowDecimal={false}
        thousandSeparator={false}
      />
    )
  }
  if (p.multiline) return <Textarea {...common} value={text} onChange={(e) => onChange(e.currentTarget.value)} autosize minRows={2} maxRows={8} />
  return <TextInput {...common} value={text} onChange={(e) => onChange(e.currentTarget.value)} spellCheck={false} />
}

function History({ connection, onClose }: { connection: Connection | null; onClose: () => void }) {
  const tenantId = useTenantId()
  const api = useApi()
  const checks = useQuery({
    queryKey: ['tenant', tenantId, 'connections', connection?.id, 'checks'],
    queryFn: () => api.get<ConnectionCheck[]>(tenantApi(tenantId, `/connections/${connection!.id}/checks`)),
    enabled: !!connection,
    refetchInterval: 3000,
  })
  return (
    <Modal opened={!!connection} onClose={onClose} title={`Tests of ${connection?.name ?? ''}`} size="xl">
      <QueryState query={checks}>
        {(items) =>
          items.length === 0 ? (
            <EmptyState>Not tested yet.</EmptyState>
          ) : (
            <Table>
              <Table.Tbody>
                {items.map((c) => (
                  <Table.Tr key={c.id}>
                    <Table.Td>
                      <StatusBadge value={c.status} />
                    </Table.Td>
                    <Table.Td>
                      <Text size="sm">{formatDateTime(c.createdAt)}</Text>
                      <Text size="xs" c="dimmed">
                        {c.requestedBy}
                        {c.durationMs !== null && ` · ${c.durationMs} ms`}
                      </Text>
                    </Table.Td>
                    <Table.Td>
                      <Text size="sm" style={{ overflowWrap: 'anywhere' }}>
                        {c.message}
                      </Text>
                    </Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          )
        }
      </QueryState>
    </Modal>
  )
}

export function ConnectionsPage() {
  const tenantId = useTenantId()
  const api = useApi()
  const { permissions } = useAccess(tenantId)
  const canManage = permissions.can('connection:manage')
  const [form, setForm] = useState<Form | null>(null)
  const [history, setHistory] = useState<Connection | null>(null)
  const key = ['tenant', tenantId, 'connections']
  const connections = useQuery({
    queryKey: key,
    queryFn: () => api.get<Connection[]>(tenantApi(tenantId, '/connections')),
    refetchInterval: 4000,
  })
  const connectors = useQuery({
    queryKey: ['tenant', tenantId, 'connectors'],
    queryFn: () => api.get<Connector[]>(tenantApi(tenantId, '/connectors')),
    staleTime: Infinity,
  })
  const environments = useQuery({
    queryKey: ['tenant', tenantId, 'environments'],
    queryFn: () => api.get<Environment[]>(tenantApi(tenantId, '/environments')),
    enabled: permissions.can('environment:read'),
  })
  const credentials = useQuery({
    queryKey: ['tenant', tenantId, 'credentials'],
    queryFn: () => api.get<Credential[]>(tenantApi(tenantId, '/credentials')),
    enabled: permissions.can('credential:read'),
  })
  const save = useActionMutation({
    action: (f: Form) => {
      const connection = {
        name: f.name.trim(),
        connector: f.connector,
        environmentId: f.environmentId,
        description: f.description,
        config: cleanConfig(f.config),
        credentialId: f.credentialId,
        pool: f.pool || null,
        operationsPerMinute: f.operationsPerMinute,
        checkIntervalMinutes: f.checkIntervalMinutes,
        enabled: f.enabled,
      }
      return f.existing
        ? api.patch<Connection>(tenantApi(tenantId, `/connections/${f.existing.id}`), { connection, version: f.existing.version })
        : api.post<Connection>(tenantApi(tenantId, '/connections'), connection)
    },
    invalidate: [key],
    successMessage: (c) => `Saved ${c.name}`,
    onSuccess: () => setForm(null),
  })
  const test = useActionMutation({
    action: (c: Connection) => api.post<Connection>(tenantApi(tenantId, `/connections/${c.id}/test`), undefined),
    invalidate: [key],
  })
  const remove = useActionMutation({
    action: (c: Connection) => api.del(tenantApi(tenantId, `/connections/${c.id}`)),
    invalidate: [key],
    successMessage: 'Connection deleted',
  })
  const connectorOf = (value: string) => connectors.data?.find((c) => c.key === value)
  const open = (c: Connection | null) =>
    setForm({
      existing: c,
      name: c?.name ?? '',
      connector: c?.connector ?? connectors.data?.[0]?.key ?? '',
      environmentId: c?.environmentId ?? null,
      description: c?.description ?? '',
      config: { ...c?.config },
      credentialId: c?.credentialId ?? null,
      pool: c?.pool ?? '',
      operationsPerMinute: c?.operationsPerMinute ?? null,
      checkIntervalMinutes: c?.checkIntervalMinutes ?? null,
      enabled: c?.enabled ?? true,
    })
  const connector = form ? connectorOf(form.connector) : undefined
  const usable = (credentials.data ?? []).filter(
    (c) => connector?.credentialTypes.includes(c.type) && (!c.environmentId || c.environmentId === form?.environmentId),
  )
  const missing = form ? missingSettings(connector, form.config) : []
  const complete = form !== null && form.name.trim() !== '' && missing.length === 0 && (!connector?.credentialTypes.length || !!form.credentialId)

  return (
    <>
      <PageHeader
        title="Connections"
        description="Databases, mail servers and other systems that workflows use through connectors. Workers make the connection, from your network."
        actions={
          canManage && (
            <Button onClick={() => open(null)} disabled={!connectors.data}>
              New connection
            </Button>
          )
        }
      />
      <QueryState query={connections}>
        {(items) =>
          items.length === 0 ? (
            <EmptyState>No connections yet.</EmptyState>
          ) : (
            <Table.ScrollContainer minWidth={900}>
              <Table striped>
                <Table.Thead>
                  <Table.Tr>
                    <Table.Th>Name</Table.Th>
                    <Table.Th>Connector</Table.Th>
                    <Table.Th>Used in</Table.Th>
                    <Table.Th>Health</Table.Th>
                    <Table.Th>Last test</Table.Th>
                    <Table.Th />
                  </Table.Tr>
                </Table.Thead>
                <Table.Tbody>
                  {items.map((c) => (
                    <Table.Tr key={c.id}>
                      <Table.Td>
                        <Code>{c.name}</Code>
                        {!c.enabled && (
                          <Text size="xs" c="orange">
                            Disabled
                          </Text>
                        )}
                        {c.description && (
                          <Text size="xs" c="dimmed">
                            {c.description}
                          </Text>
                        )}
                      </Table.Td>
                      <Table.Td>
                        <Text size="sm">{connectorOf(c.connector)?.name ?? c.connector}</Text>
                        <Text size="xs" c="dimmed">
                          {[
                            ...new Set(
                              (connectorOf(c.connector)?.config ?? [])
                                .filter((p) => p.type === 'HOST' && c.config[p.name])
                                .map((p) => String(c.config[p.name])),
                            ),
                          ].join(', ')}
                        </Text>
                      </Table.Td>
                      <Table.Td>
                        <Text size="sm">{c.environmentId ? (c.environmentName ?? c.environmentId) : 'All environments'}</Text>
                      </Table.Td>
                      <Table.Td maw={320}>
                        <StatusBadge value={c.checking ? 'TESTING' : c.health} />
                        <Text size="xs" c={c.health === 'FAILED' ? 'red' : 'dimmed'} style={{ overflowWrap: 'anywhere' }}>
                          {c.healthMessage || (c.health === 'UNKNOWN' ? 'Not tested with these settings' : '')}
                        </Text>
                        {c.restsUntil && (
                          <Text size="xs" c="orange">
                            {c.failuresInRow} failures in a row.{' '}
                            {new Date(c.restsUntil) > new Date()
                              ? `Tasks wait until ${new Date(c.restsUntil).toLocaleTimeString()}. A successful test ends the wait.`
                              : 'One task at a time tries it again.'}
                          </Text>
                        )}
                      </Table.Td>
                      <Table.Td>
                        <Text size="sm">{formatDateTime(c.healthAt)}</Text>
                      </Table.Td>
                      <Table.Td>
                        <Group gap={4} justify="flex-end" wrap="nowrap">
                          {canManage && (
                            <Tooltip label="Test connection">
                              <ActionIcon variant="subtle" aria-label={`Test ${c.name}`} loading={c.checking} onClick={() => test.mutate(c)}>
                                <IconPlugConnected size={16} />
                              </ActionIcon>
                            </Tooltip>
                          )}
                          <Tooltip label="Earlier tests">
                            <ActionIcon variant="subtle" aria-label={`Tests of ${c.name}`} onClick={() => setHistory(c)}>
                              <IconHistory size={16} />
                            </ActionIcon>
                          </Tooltip>
                          {canManage && (
                            <>
                              <Tooltip label="Edit">
                                <ActionIcon variant="subtle" aria-label={`Edit ${c.name}`} onClick={() => open(c)}>
                                  <IconPencil size={16} />
                                </ActionIcon>
                              </Tooltip>
                              <Tooltip label="Delete">
                                <ActionIcon
                                  variant="subtle"
                                  color="red"
                                  aria-label={`Delete ${c.name}`}
                                  onClick={() => {
                                    if (window.confirm(`Delete ${c.name}? Workflows that use it will stop working.`)) remove.mutate(c)
                                  }}
                                >
                                  <IconTrash size={16} />
                                </ActionIcon>
                              </Tooltip>
                            </>
                          )}
                        </Group>
                      </Table.Td>
                    </Table.Tr>
                  ))}
                </Table.Tbody>
              </Table>
            </Table.ScrollContainer>
          )
        }
      </QueryState>
      <History connection={history} onClose={() => setHistory(null)} />
      <Modal opened={form !== null} onClose={() => setForm(null)} title={form?.existing ? 'Edit connection' : 'New connection'} size="lg">
        {form && (
          <form
            onSubmit={(e) => {
              e.preventDefault()
              if (complete) save.mutate(form)
            }}
          >
            <Stack>
              <Select
                label="Connector"
                required
                disabled={!!form.existing}
                data={(connectors.data ?? []).map((c) => ({ value: c.key, label: c.name }))}
                value={form.connector}
                onChange={(v) => setForm({ ...form, connector: v ?? '', config: {}, credentialId: null })}
                description={connector?.description}
                allowDeselect={false}
              />
              <TextInput
                label="Name"
                description="Workflows use the connection by this name. Letters, digits and '_'."
                required
                disabled={!!form.existing}
                value={form.name}
                onChange={(e) => setForm({ ...form, name: e.currentTarget.value })}
              />
              <Select
                label="Used in"
                disabled={!!form.existing}
                data={[{ value: '', label: 'All environments' }, ...(environments.data ?? []).map((env) => ({ value: env.id, label: env.name }))]}
                value={form.environmentId ?? ''}
                onChange={(v) => setForm({ ...form, environmentId: v || null, credentialId: null })}
                allowDeselect={false}
              />
              {connector?.config.map((p) => (
                <SettingInput
                  key={p.name}
                  parameter={p}
                  value={form.config[p.name]}
                  onChange={(v) => setForm({ ...form, config: { ...form.config, [p.name]: v } })}
                />
              ))}
              {!!connector?.credentialTypes.length && (
                <Select
                  label="Credential"
                  required
                  description="Its allowed hosts must include the servers above."
                  data={usable.map((c) => ({ value: c.id, label: c.environmentName ? `${c.name} (${c.environmentName})` : c.name }))}
                  value={form.credentialId}
                  onChange={(v) => setForm({ ...form, credentialId: v })}
                  nothingFoundMessage="Create a suitable credential first"
                />
              )}
              {usable.length === 0 && !!connector?.credentialTypes.length && (
                <Alert color="yellow">Create a suitable credential on the Credentials page first. This connector accepts: {connector.credentialTypes.map((t) => CREDENTIAL_TYPES[t]).join(', ')}.</Alert>
              )}
              <TextInput
                label="Worker pool"
                description="Only workers of this pool can reach the system. Empty: any worker."
                value={form.pool}
                onChange={(e) => setForm({ ...form, pool: e.currentTarget.value })}
              />
              <Group grow align="flex-start">
                <NumberInput
                  label="Operations per minute"
                  description="Empty: no limit."
                  min={1}
                  max={10000}
                  allowDecimal={false}
                  value={form.operationsPerMinute ?? ''}
                  onChange={(v) => setForm({ ...form, operationsPerMinute: typeof v === 'number' ? v : null })}
                />
                <NumberInput
                  label="Test every (minutes)"
                  description="5 to 1440. Empty: only on request."
                  min={5}
                  max={1440}
                  allowDecimal={false}
                  value={form.checkIntervalMinutes ?? ''}
                  onChange={(v) => setForm({ ...form, checkIntervalMinutes: typeof v === 'number' ? v : null })}
                />
              </Group>
              <TextInput label="Description" value={form.description} onChange={(e) => setForm({ ...form, description: e.currentTarget.value })} />
              <Switch label="Enabled" checked={form.enabled} onChange={(e) => setForm({ ...form, enabled: e.currentTarget.checked })} />
              <Group justify="flex-end">
                {missing.length > 0 && (
                  <Text size="xs" c="dimmed">
                    Still needed: {missing.join(', ')}
                  </Text>
                )}
                <Button variant="default" onClick={() => setForm(null)}>
                  Cancel
                </Button>
                <Button type="submit" loading={save.isPending} disabled={!complete}>
                  Save
                </Button>
              </Group>
            </Stack>
          </form>
        )}
      </Modal>
    </>
  )
}
