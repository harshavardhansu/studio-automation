import { ActionIcon, Alert, Button, Code, Group, Modal, PasswordInput, Select, Stack, Table, TagsInput, Text, Textarea, TextInput, Tooltip } from '@mantine/core'
import { IconPencil, IconRefresh, IconTrash } from '@tabler/icons-react'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { useApi } from '../api/client'
import { tenantApi, useAccess, useTenantId } from '../api/hooks'
import type { Credential, CredentialStore, CredentialType, Environment } from '../api/types'
import { EmptyState, PageHeader, QueryState } from '../components/common'
import { formatDateTime, useActionMutation } from '../components/helpers'

const TYPES: Record<CredentialType, { label: string; fields: { name: string; label: string; secret: boolean; multiline?: boolean }[] }> = {
  BEARER_TOKEN: { label: 'Bearer token', fields: [{ name: 'token', label: 'Token', secret: true }] },
  API_KEY: { label: 'API key', fields: [{ name: 'key', label: 'Key', secret: true }] },
  BASIC: {
    label: 'User name and password',
    fields: [
      { name: 'username', label: 'User name', secret: false },
      { name: 'password', label: 'Password', secret: true },
    ],
  },
  SSH_KEY: {
    label: 'User name and SSH key',
    fields: [
      { name: 'username', label: 'User name', secret: false },
      { name: 'privateKey', label: 'Private key (without a passphrase)', secret: true, multiline: true },
    ],
  },
  OAUTH2_SECRET: {
    label: 'OAuth2 app with a client secret',
    fields: [
      { name: 'clientId', label: 'Client id', secret: false },
      { name: 'clientSecret', label: 'Client secret', secret: true },
    ],
  },
  OAUTH2_CERTIFICATE: {
    label: 'OAuth2 app with a certificate',
    fields: [
      { name: 'clientId', label: 'Client id', secret: false },
      { name: 'certificate', label: 'Certificate (PEM)', secret: false, multiline: true },
      { name: 'privateKey', label: 'Private key (PEM, without a password)', secret: true, multiline: true },
    ],
  },
}

type Form = {
  mode: 'create' | 'edit' | 'rotate'
  credential: Credential | null
  name: string
  type: CredentialType
  headerName: string
  tokenUrl: string
  scope: string
  environmentId: string | null
  allowedHosts: string[]
  description: string
  values: Record<string, string>
}

const EMPTY: Form = {
  mode: 'create',
  credential: null,
  name: '',
  type: 'BEARER_TOKEN',
  headerName: 'X-Api-Key',
  tokenUrl: '',
  scope: '',
  environmentId: null,
  allowedHosts: [],
  description: '',
  values: {},
}

const isOAuth2 = (type: CredentialType) => type.startsWith('OAUTH2')

const TITLES = { create: 'New credential', edit: 'Edit credential', rotate: 'Replace value' }

export function CredentialsPage() {
  const tenantId = useTenantId()
  const api = useApi()
  const { permissions } = useAccess(tenantId)
  const canManage = permissions.can('credential:manage')
  const [form, setForm] = useState<Form | null>(null)
  const key = ['tenant', tenantId, 'credentials']

  const credentials = useQuery({ queryKey: key, queryFn: () => api.get<Credential[]>(tenantApi(tenantId, '/credentials')) })
  const store = useQuery({
    queryKey: ['tenant', tenantId, 'credential-store'],
    queryFn: () => api.get<CredentialStore>(tenantApi(tenantId, '/credential-store')),
  })
  const environments = useQuery({
    queryKey: ['tenant', tenantId, 'environments'],
    queryFn: () => api.get<Environment[]>(tenantApi(tenantId, '/environments')),
    enabled: permissions.can('environment:read'),
  })

  const save = useActionMutation({
    action: (f: Form) => {
      const path = `/credentials/${f.credential?.id ?? ''}`
      if (f.mode === 'rotate') {
        return api.post<Credential>(tenantApi(tenantId, `${path}/rotate`), { values: f.values, version: f.credential?.version })
      }
      if (f.mode === 'edit') {
        return api.patch<Credential>(tenantApi(tenantId, path), {
          description: f.description,
          allowedHosts: f.allowedHosts,
          version: f.credential?.version,
        })
      }
      return api.post<Credential>(tenantApi(tenantId, '/credentials'), {
        name: f.name.trim(),
        type: f.type,
        headerName: f.type === 'API_KEY' ? f.headerName : null,
        tokenUrl: isOAuth2(f.type) ? f.tokenUrl.trim() : null,
        scope: isOAuth2(f.type) ? f.scope.trim() : null,
        environmentId: f.environmentId,
        allowedHosts: f.allowedHosts,
        description: f.description,
        values: f.values,
      })
    },
    invalidate: [key],
    successMessage: (c) => `Saved ${c.name}`,
    onSuccess: () => setForm(null),
  })
  const remove = useActionMutation({
    action: (c: Credential) => api.del(tenantApi(tenantId, `/credentials/${c.id}`)),
    invalidate: [key],
    successMessage: 'Credential deleted',
  })

  const open = (mode: 'edit' | 'rotate', c: Credential) =>
    setForm({ ...EMPTY, mode, credential: c, name: c.name, type: c.type, allowedHosts: c.allowedHosts, description: c.description })
  const complete =
    form !== null &&
    (form.mode === 'edit' || TYPES[form.type].fields.every((f) => form.values[f.name]?.trim())) &&
    (form.mode !== 'create' || !isOAuth2(form.type) || form.tokenUrl.trim() !== '') &&
    (form.mode === 'rotate' || (form.allowedHosts.length > 0 && form.name.trim() !== ''))

  return (
    <>
      <PageHeader
        title="Credentials"
        description="Passwords, keys and tokens that workflows use by name. Values are stored in the secret store and can never be read back here."
        actions={canManage && store.data?.configured && <Button onClick={() => setForm(EMPTY)}>New credential</Button>}
      />
      {store.data && !store.data.configured && (
        <Alert color="yellow" title="No secret store is configured" mb="md">
          Credentials cannot be created or used until an administrator connects {store.data.kind}.
        </Alert>
      )}
      <QueryState query={credentials}>
        {(items) =>
          items.length === 0 ? (
            <EmptyState>No credentials yet.</EmptyState>
          ) : (
            <Table.ScrollContainer minWidth={900}>
              <Table striped>
                <Table.Thead>
                  <Table.Tr>
                    <Table.Th>Name</Table.Th>
                    <Table.Th>Type</Table.Th>
                    <Table.Th>Used in</Table.Th>
                    <Table.Th>Allowed hosts</Table.Th>
                    <Table.Th>Value set</Table.Th>
                    <Table.Th>Last used</Table.Th>
                    <Table.Th />
                  </Table.Tr>
                </Table.Thead>
                <Table.Tbody>
                  {items.map((c) => (
                    <Table.Tr key={c.id}>
                      <Table.Td>
                        <Code>{c.name}</Code>
                        {c.description && (
                          <Text size="xs" c="dimmed">
                            {c.description}
                          </Text>
                        )}
                      </Table.Td>
                      <Table.Td>
                        <Text size="sm">{TYPES[c.type].label}</Text>
                        {c.tokenUrl && (
                          <Text size="xs" c="dimmed" style={{ wordBreak: 'break-all' }}>
                            {c.tokenUrl}
                          </Text>
                        )}
                        {c.headerName && (
                          <Text size="xs" c="dimmed">
                            Header {c.headerName}
                          </Text>
                        )}
                      </Table.Td>
                      <Table.Td>
                        <Text size="sm">{c.environmentId ? (c.environmentName ?? c.environmentId) : 'All environments'}</Text>
                      </Table.Td>
                      <Table.Td>
                        <Text size="sm">{c.allowedHosts.join(', ')}</Text>
                      </Table.Td>
                      <Table.Td>
                        <Text size="sm">{formatDateTime(c.rotatedAt)}</Text>
                      </Table.Td>
                      <Table.Td>
                        <Text size="sm">{formatDateTime(c.lastUsedAt)}</Text>
                      </Table.Td>
                      <Table.Td>
                        {canManage && (
                          <Group gap={4} justify="flex-end" wrap="nowrap">
                            <Tooltip label="Replace value">
                              <ActionIcon variant="subtle" aria-label={`Replace the value of ${c.name}`} onClick={() => open('rotate', c)}>
                                <IconRefresh size={16} />
                              </ActionIcon>
                            </Tooltip>
                            <Tooltip label="Edit">
                              <ActionIcon variant="subtle" aria-label={`Edit ${c.name}`} onClick={() => open('edit', c)}>
                                <IconPencil size={16} />
                              </ActionIcon>
                            </Tooltip>
                            <Tooltip label="Delete">
                              <ActionIcon
                                variant="subtle"
                                color="red"
                                aria-label={`Delete ${c.name}`}
                                onClick={() => {
                                  if (window.confirm(`Delete ${c.name}? Workflows that use it will stop working. This cannot be undone.`)) remove.mutate(c)
                                }}
                              >
                                <IconTrash size={16} />
                              </ActionIcon>
                            </Tooltip>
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
      <Modal opened={form !== null} onClose={() => setForm(null)} title={form ? TITLES[form.mode] : ''} size="lg">
        {form && (
          <form
            autoComplete="off"
            onSubmit={(e) => {
              e.preventDefault()
              if (complete) save.mutate(form)
            }}
          >
            <Stack>
              <TextInput
                label="Name"
                description="Workflows use the credential by this name. Letters, digits and '_'."
                required
                disabled={form.mode !== 'create'}
                value={form.name}
                onChange={(e) => setForm({ ...form, name: e.currentTarget.value })}
              />
              {form.mode === 'create' && (
                <>
                  <Select
                    label="Type"
                    data={Object.entries(TYPES).map(([value, t]) => ({ value, label: t.label }))}
                    value={form.type}
                    onChange={(v) => setForm({ ...form, type: (v ?? 'BEARER_TOKEN') as CredentialType, values: {} })}
                    allowDeselect={false}
                  />
                  {form.type === 'API_KEY' && (
                    <TextInput
                      label="Header"
                      description="The request header that carries the key."
                      required
                      value={form.headerName}
                      onChange={(e) => setForm({ ...form, headerName: e.currentTarget.value })}
                    />
                  )}
                  {isOAuth2(form.type) && (
                    <>
                      <TextInput
                        label="Token address"
                        description="For Microsoft 365: https://login.microsoftonline.com/<directory id>/oauth2/v2.0/token. Its host must be an allowed host, too."
                        required
                        value={form.tokenUrl}
                        onChange={(e) => setForm({ ...form, tokenUrl: e.currentTarget.value })}
                      />
                      <TextInput
                        label="Scope"
                        description="For Microsoft 365: https://graph.microsoft.com/.default"
                        value={form.scope}
                        onChange={(e) => setForm({ ...form, scope: e.currentTarget.value })}
                      />
                    </>
                  )}
                  <Select
                    label="Used in"
                    description="A credential for one environment is used there instead of one for all environments with the same name."
                    data={[{ value: '', label: 'All environments' }, ...(environments.data ?? []).map((env) => ({ value: env.id, label: env.name }))]}
                    value={form.environmentId ?? ''}
                    onChange={(v) => setForm({ ...form, environmentId: v || null })}
                    allowDeselect={false}
                  />
                </>
              )}
              {form.mode !== 'rotate' && (
                <>
                  <TagsInput
                    label="Allowed hosts"
                    description="The value is only ever sent to these hosts, for example api.example.com or *.example.com. Press Enter after each."
                    required
                    value={form.allowedHosts}
                    onChange={(allowedHosts) => setForm({ ...form, allowedHosts })}
                  />
                  <TextInput label="Description" value={form.description} onChange={(e) => setForm({ ...form, description: e.currentTarget.value })} />
                </>
              )}
              {form.mode !== 'edit' &&
                TYPES[form.type].fields.map((f) => {
                  if (f.multiline) {
                    return (
                      <Textarea
                        key={f.name}
                        label={f.label}
                        required
                        autosize
                        minRows={3}
                        maxRows={6}
                        autoComplete="off"
                        spellCheck={false}
                        // Browsers have no hidden multi-line field.
                        styles={f.secret ? { input: { WebkitTextSecurity: 'disc' } as React.CSSProperties } : undefined}
                        value={form.values[f.name] ?? ''}
                        onChange={(e) => setForm({ ...form, values: { ...form.values, [f.name]: e.currentTarget.value } })}
                      />
                    )
                  }
                  const Input = f.secret ? PasswordInput : TextInput
                  return (
                    <Input
                      key={f.name}
                      label={f.label}
                      required
                      autoComplete="new-password"
                      value={form.values[f.name] ?? ''}
                      onChange={(e) => setForm({ ...form, values: { ...form.values, [f.name]: e.currentTarget.value } })}
                    />
                  )
                })}
              <Group justify="flex-end">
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
