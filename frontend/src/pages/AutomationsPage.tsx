import { Anchor, Badge, Button, Group, Modal, Pagination, Select, Table, Text, TextInput } from '@mantine/core'
import { useDebouncedValue } from '@mantine/hooks'
import { IconSearch } from '@tabler/icons-react'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router'
import { useApi } from '../api/client'
import { tenantApi, useAccess, useTenantId } from '../api/hooks'
import type { Automation, Member, Page, Project, Workspace } from '../api/types'
import { AutomationForm } from '../components/AutomationForm'
import { EmptyState, PageHeader, QueryState, StatusBadge } from '../components/common'
import { emptyAutomation, formatDateTime, useActionMutation, type AutomationFormValues } from '../components/helpers'

const PAGE_SIZE = 25

export function AutomationsPage() {
  const tenantId = useTenantId()
  const api = useApi()
  const navigate = useNavigate()
  const { permissions } = useAccess(tenantId)
  const [params, setParams] = useSearchParams()
  const [search, setSearch] = useState(params.get('q') ?? '')
  const [debouncedSearch] = useDebouncedValue(search, 300)
  const [creating, setCreating] = useState(false)
  const [createProjectId, setCreateProjectId] = useState<string | null>(null)

  const workspaceId = params.get('workspaceId') ?? ''
  const projectId = params.get('projectId') ?? ''
  const status = params.get('status') ?? 'ACTIVE'
  const page = Number(params.get('page') ?? '1')

  const updateParam = (key: string, value: string | null) => {
    const next = new URLSearchParams(params)
    if (value) next.set(key, value)
    else next.delete(key)
    if (key !== 'page') next.delete('page')
    if (key === 'workspaceId') next.delete('projectId')
    setParams(next, { replace: true })
  }

  const workspaces = useQuery({
    queryKey: ['tenant', tenantId, 'workspaces'],
    queryFn: () => api.get<Workspace[]>(tenantApi(tenantId, '/workspaces')),
  })
  const projects = useQuery({
    queryKey: ['tenant', tenantId, 'workspaces', workspaceId, 'projects'],
    queryFn: () => api.get<Project[]>(tenantApi(tenantId, `/workspaces/${workspaceId}/projects`)),
    enabled: !!workspaceId && permissions.can('project:read', workspaceId),
  })
  const members = useQuery({
    queryKey: ['tenant', tenantId, 'members', 'all'],
    queryFn: () => api.get<Page<Member>>(tenantApi(tenantId, '/members?size=200')),
    enabled: permissions.can('user:read'),
  })

  const query = new URLSearchParams({ page: String(page - 1), size: String(PAGE_SIZE) })
  if (workspaceId) query.set('workspaceId', workspaceId)
  if (projectId) query.set('projectId', projectId)
  if (status !== 'ALL') query.set('status', status)
  if (debouncedSearch.trim()) query.set('q', debouncedSearch.trim())
  const automations = useQuery({
    queryKey: ['tenant', tenantId, 'automations', query.toString()],
    queryFn: () => api.get<Page<Automation>>(tenantApi(tenantId, `/automations?${query}`)),
  })

  const create = useActionMutation({
    action: (values: AutomationFormValues) =>
      api.post<Automation>(tenantApi(tenantId, `/projects/${createProjectId}/automations`), {
        name: values.name,
        description: values.description,
        businessProcess: values.businessProcess,
        criticality: values.criticality,
        ownerUserId: values.ownerUserId,
        tags: values.tags,
      }),
    invalidate: [['tenant', tenantId]],
    successMessage: (a) => `Automation "${a.name}" registered`,
    onSuccess: (a) => navigate(`/t/${tenantId}/automations/${a.id}`),
  })

  // Projects a user may add automations to: every project of workspaces where they hold automation:manage.
  const manageableWorkspaces = (workspaces.data ?? []).filter((w) => w.status === 'ACTIVE' && permissions.can('automation:manage', w.id))
  const [createWorkspaceId, setCreateWorkspaceId] = useState<string | null>(null)
  const createProjects = useQuery({
    queryKey: ['tenant', tenantId, 'workspaces', createWorkspaceId, 'projects'],
    queryFn: () => api.get<Project[]>(tenantApi(tenantId, `/workspaces/${createWorkspaceId}/projects`)),
    enabled: !!createWorkspaceId && permissions.can('project:read', createWorkspaceId),
  })

  return (
    <>
      <PageHeader
        title="Automations"
        description="Every automation with its owner and purpose. Open one to run it or to change its workflow in the Studio."
        actions={manageableWorkspaces.length > 0 && <Button onClick={() => setCreating(true)}>Register automation</Button>}
      />
      <Group mb="md" gap="sm" wrap="wrap">
        <TextInput
          placeholder="Search name, description, process or tag"
          leftSection={<IconSearch size={16} />}
          value={search}
          onChange={(e) => {
            setSearch(e.currentTarget.value)
            updateParam('q', e.currentTarget.value || null)
          }}
          w={320}
        />
        <Select
          placeholder="All workspaces"
          clearable
          data={(workspaces.data ?? []).map((w) => ({ value: w.id, label: w.name }))}
          value={workspaceId || null}
          onChange={(value) => updateParam('workspaceId', value)}
          w={200}
        />
        {workspaceId && projects.data && (
          <Select
            placeholder="All projects"
            clearable
            data={projects.data.map((p) => ({ value: p.id, label: p.name }))}
            value={projectId || null}
            onChange={(value) => updateParam('projectId', value)}
            w={200}
          />
        )}
        <Select
          data={[
            { value: 'ACTIVE', label: 'Active' },
            { value: 'ARCHIVED', label: 'Archived' },
            { value: 'ALL', label: 'All statuses' },
          ]}
          value={status}
          onChange={(value) => updateParam('status', value === 'ACTIVE' ? null : value)}
          allowDeselect={false}
          w={150}
        />
      </Group>
      <QueryState query={automations}>
        {(result) =>
          result.items.length === 0 ? (
            <EmptyState>No automations match these filters.</EmptyState>
          ) : (
            <>
              <Table.ScrollContainer minWidth={800}>
                <Table striped highlightOnHover>
                  <Table.Thead>
                    <Table.Tr>
                      <Table.Th>Automation</Table.Th>
                      <Table.Th>Workspace / project</Table.Th>
                      <Table.Th>Criticality</Table.Th>
                      <Table.Th>Owner</Table.Th>
                      <Table.Th>Latest version</Table.Th>
                      <Table.Th>Status</Table.Th>
                      <Table.Th>Updated</Table.Th>
                    </Table.Tr>
                  </Table.Thead>
                  <Table.Tbody>
                    {result.items.map((a) => (
                      <Table.Tr key={a.id}>
                        <Table.Td>
                          <Anchor component={Link} to={`/t/${tenantId}/automations/${a.id}`}>
                            {a.name}
                          </Anchor>
                          <Group gap={4} mt={2}>
                            {a.tags.map((tag) => (
                              <Badge key={tag} size="xs" variant="outline">
                                {tag}
                              </Badge>
                            ))}
                          </Group>
                        </Table.Td>
                        <Table.Td>
                          <Text size="sm">{a.workspaceName}</Text>
                          <Text size="xs" c="dimmed">
                            {a.projectName}
                          </Text>
                        </Table.Td>
                        <Table.Td>
                          <StatusBadge value={a.criticality} />
                        </Table.Td>
                        <Table.Td>{a.ownerEmail ?? '—'}</Table.Td>
                        <Table.Td>{a.latestVersion ? `v${a.latestVersion}` : '—'}</Table.Td>
                        <Table.Td>
                          <StatusBadge value={a.status} />
                        </Table.Td>
                        <Table.Td>{formatDateTime(a.updatedAt)}</Table.Td>
                      </Table.Tr>
                    ))}
                  </Table.Tbody>
                </Table>
              </Table.ScrollContainer>
              <Group justify="space-between" mt="md">
                <Text size="sm" c="dimmed">
                  {result.totalItems} automation{result.totalItems === 1 ? '' : 's'}
                </Text>
                {result.totalItems > PAGE_SIZE && (
                  <Pagination
                    total={Math.ceil(result.totalItems / PAGE_SIZE)}
                    value={page}
                    onChange={(value) => updateParam('page', String(value))}
                  />
                )}
              </Group>
            </>
          )
        }
      </QueryState>

      <Modal opened={creating} onClose={() => setCreating(false)} title="Register automation" size="lg">
        <AutomationForm
          initial={emptyAutomation}
          members={members.data?.items}
          submitting={create.isPending}
          onCancel={() => setCreating(false)}
          onSubmit={(values) => {
            if (createProjectId) create.mutate(values)
          }}
        >
          <Group grow>
            <Select
              label="Workspace"
              required
              data={manageableWorkspaces.map((w) => ({ value: w.id, label: w.name }))}
              value={createWorkspaceId}
              onChange={(value) => {
                setCreateWorkspaceId(value)
                setCreateProjectId(null)
              }}
            />
            <Select
              label="Project"
              required
              disabled={!createWorkspaceId}
              data={(createProjects.data ?? []).filter((p) => p.status === 'ACTIVE').map((p) => ({ value: p.id, label: p.name }))}
              value={createProjectId}
              onChange={setCreateProjectId}
              nothingFoundMessage="No active projects; create one in the workspace first"
            />
          </Group>
        </AutomationForm>
      </Modal>
    </>
  )
}
