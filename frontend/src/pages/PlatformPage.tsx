import { Alert, Button, Group, Modal, Select, Stack, Table, Tabs, Text, TextInput } from '@mantine/core'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { useApi } from '../api/client'
import { useMe } from '../api/hooks'
import type { Organization, PlatformTenant } from '../api/types'
import { AuditTable } from '../components/AuditTable'
import { SystemStatus } from '../components/SystemStatus'
import { ButtonsHead, EmptyState, PageHeader, QueryState, StatusBadge, WideTable } from '../components/common'
import { formatDateTime, useActionMutation } from '../components/helpers'
import { asSlug, following } from '../components/suggest'

export function PlatformPage() {
  const me = useMe()
  if (me.data && !me.data.platformAdmin) {
    return <Alert color="orange">Platform administration is limited to platform administrators.</Alert>
  }
  return (
    <>
      <PageHeader
        title="Platform administration"
        description="Organizations and tenants. Platform administrators have no access to tenant data unless made a member."
      />
      <Tabs defaultValue="tenants" keepMounted={false}>
        <Tabs.List mb="md">
          <Tabs.Tab value="tenants">Tenants</Tabs.Tab>
          <Tabs.Tab value="organizations">Organizations</Tabs.Tab>
          <Tabs.Tab value="audit">Platform audit</Tabs.Tab>
          <Tabs.Tab value="system">System</Tabs.Tab>
        </Tabs.List>
        <Tabs.Panel value="tenants">
          <TenantsTab />
        </Tabs.Panel>
        <Tabs.Panel value="organizations">
          <OrganizationsTab />
        </Tabs.Panel>
        <Tabs.Panel value="system">
          <SystemStatus />
        </Tabs.Panel>
        <Tabs.Panel value="audit">
          <AuditTable basePath="/platform/audit-events" filters={new URLSearchParams()} queryKey={['platform']} />
        </Tabs.Panel>
      </Tabs>
    </>
  )
}

function useOrganizations() {
  const api = useApi()
  return useQuery({ queryKey: ['platform', 'organizations'], queryFn: () => api.get<Organization[]>('/platform/organizations') })
}

function OrganizationsTab() {
  const api = useApi()
  const organizations = useOrganizations()
  const [creating, setCreating] = useState(false)
  const [name, setName] = useState('')
  const [slug, setSlug] = useState('')
  const create = useActionMutation({
    action: () => api.post<Organization>('/platform/organizations', { name, slug }),
    invalidate: [['platform']],
    successMessage: (o) => `Organization "${o.name}" created`,
    onSuccess: () => {
      setCreating(false)
      setName('')
      setSlug('')
    },
  })
  return (
    <>
      <Group justify="flex-end" mb="sm">
        <Button onClick={() => setCreating(true)}>New organization</Button>
      </Group>
      <QueryState query={organizations}>
        {(items) =>
          items.length === 0 ? (
            <EmptyState>No organizations yet.</EmptyState>
          ) : (
            <WideTable striped>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Organization</Table.Th>
                  <Table.Th>Tenants</Table.Th>
                  <Table.Th>Status</Table.Th>
                  <Table.Th>Created</Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {items.map((o) => (
                  <Table.Tr key={o.id}>
                    <Table.Td>
                      <Text size="sm">{o.name}</Text>
                      <Text size="xs" c="dimmed">
                        {o.slug}
                      </Text>
                    </Table.Td>
                    <Table.Td>{o.tenantCount}</Table.Td>
                    <Table.Td>
                      <StatusBadge value={o.status} />
                    </Table.Td>
                    <Table.Td>{formatDateTime(o.createdAt)}</Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </WideTable>
          )
        }
      </QueryState>
      <Modal opened={creating} onClose={() => setCreating(false)} title="New organization">
        <Stack
          component="form"
          onSubmit={(e) => {
            e.preventDefault()
            create.mutate(undefined)
          }}
        >
          <TextInput
            label="Name"
            required
            value={name}
            onChange={(e) => {
              const value = e.currentTarget.value
              setSlug(following(slug, name, value, asSlug))
              setName(value)
            }}
          />
          <TextInput
            label="Short name"
            required
            description="Lowercase letters, digits and hyphens"
            pattern="[a-z0-9][a-z0-9-]{1,62}"
            title="At least two characters: lowercase letters, digits and hyphens"
            value={slug}
            onChange={(e) => setSlug(e.currentTarget.value)}
          />
          <Group justify="flex-end">
            <Button variant="default" onClick={() => setCreating(false)}>
              Cancel
            </Button>
            <Button type="submit" loading={create.isPending} disabled={!name.trim() || !slug}>
              Create
            </Button>
          </Group>
        </Stack>
      </Modal>
    </>
  )
}

function TenantsTab() {
  const api = useApi()
  const organizations = useOrganizations()
  const tenants = useQuery({ queryKey: ['platform', 'tenants'], queryFn: () => api.get<PlatformTenant[]>('/platform/tenants') })
  const [creating, setCreating] = useState(false)
  const [form, setForm] = useState({ organizationId: '', name: '', slug: '', initialAdminEmail: '', initialAdminDisplayName: '' })
  const invalidate = [['platform'], ['me']]
  const create = useActionMutation({
    action: () => api.post<PlatformTenant>('/platform/tenants', { ...form, organizationId }),
    invalidate,
    successMessage: (t) => `Tenant "${t.name}" created; ${form.initialAdminEmail} is its administrator`,
    onSuccess: () => {
      setCreating(false)
      setForm({ organizationId: '', name: '', slug: '', initialAdminEmail: '', initialAdminDisplayName: '' })
    },
  })
  const setStatus = useActionMutation({
    action: (t: PlatformTenant) =>
      api.patch<PlatformTenant>(`/platform/tenants/${t.id}`, { status: t.status === 'ACTIVE' ? 'SUSPENDED' : 'ACTIVE', version: t.version }),
    invalidate,
    successMessage: (t) => `Tenant "${t.name}" is now ${t.status.toLowerCase()}`,
  })
  const only = organizations.data?.length === 1 ? organizations.data[0].id : ''
  const organizationId = form.organizationId || only
  const complete = organizationId && form.name.trim() && form.slug && form.initialAdminEmail && form.initialAdminDisplayName.trim()

  return (
    <>
      <Group justify="flex-end" mb="sm">
        <Button onClick={() => setCreating(true)} disabled={(organizations.data ?? []).length === 0}>
          New tenant
        </Button>
      </Group>
      <QueryState query={tenants}>
        {(items) =>
          items.length === 0 ? (
            <EmptyState>No tenants yet. Create an organization first, then a tenant within it.</EmptyState>
          ) : (
            <WideTable minWidth={700} striped>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Tenant</Table.Th>
                  <Table.Th>Organization</Table.Th>
                  <Table.Th>Members</Table.Th>
                  <Table.Th>Status</Table.Th>
                  <Table.Th>Created</Table.Th>
                  <ButtonsHead />
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {items.map((t) => (
                  <Table.Tr key={t.id}>
                    <Table.Td>
                      <Text size="sm">{t.name}</Text>
                      <Text size="xs" c="dimmed">
                        {t.slug}
                      </Text>
                    </Table.Td>
                    <Table.Td>{t.organizationName}</Table.Td>
                    <Table.Td>{t.memberCount}</Table.Td>
                    <Table.Td>
                      <StatusBadge value={t.status} />
                    </Table.Td>
                    <Table.Td>{formatDateTime(t.createdAt)}</Table.Td>
                    <Table.Td>
                      <Button
                        size="xs"
                        variant="subtle"
                        color={t.status === 'ACTIVE' ? 'red' : 'green'}
                        loading={setStatus.isPending && setStatus.variables?.id === t.id}
                        onClick={() => {
                          const verb = t.status === 'ACTIVE' ? 'Suspend' : 'Reactivate'
                          const warning = t.status === 'ACTIVE' ? ' Its members lose access and no new executions start until it is reactivated. What is running now comes to its end.' : ''
                          if (window.confirm(`${verb} tenant "${t.name}"?${warning}`)) setStatus.mutate(t)
                        }}
                      >
                        {t.status === 'ACTIVE' ? 'Suspend' : 'Reactivate'}
                      </Button>
                    </Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </WideTable>
          )
        }
      </QueryState>
      <Modal opened={creating} onClose={() => setCreating(false)} title="New tenant">
        <Stack
          component="form"
          onSubmit={(e) => {
            e.preventDefault()
            create.mutate(undefined)
          }}
        >
          <Select
            label="Organization"
            required
            data={(organizations.data ?? []).map((o) => ({ value: o.id, label: o.name }))}
            value={organizationId || null}
            onChange={(value) => setForm({ ...form, organizationId: value ?? '' })}
            allowDeselect={false}
          />
          <TextInput
            label="Tenant name"
            required
            value={form.name}
            onChange={(e) => {
              const value = e.currentTarget.value
              setForm({ ...form, name: value, slug: following(form.slug, form.name, value, asSlug) })
            }}
          />
          <TextInput
            label="Short name"
            required
            description="Lowercase letters, digits and hyphens"
            pattern="[a-z0-9][a-z0-9-]{1,62}"
            title="At least two characters: lowercase letters, digits and hyphens"
            value={form.slug}
            onChange={(e) => setForm({ ...form, slug: e.currentTarget.value })}
          />
          <TextInput
            label="Email of the first administrator"
            description="The person gets access when they sign in with this verified email."
            type="email"
            required
            value={form.initialAdminEmail}
            onChange={(e) => setForm({ ...form, initialAdminEmail: e.currentTarget.value })}
          />
          <TextInput
            label="Name of the first administrator"
            required
            value={form.initialAdminDisplayName}
            onChange={(e) => setForm({ ...form, initialAdminDisplayName: e.currentTarget.value })}
          />
          <Group justify="flex-end">
            <Button variant="default" onClick={() => setCreating(false)}>
              Cancel
            </Button>
            <Button type="submit" loading={create.isPending} disabled={!complete}>
              Create tenant
            </Button>
          </Group>
        </Stack>
      </Modal>
    </>
  )
}
