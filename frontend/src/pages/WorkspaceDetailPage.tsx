import { ActionIcon, Anchor, Breadcrumbs, Button, Group, Table, Text } from '@mantine/core'
import { IconPencil } from '@tabler/icons-react'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { Link, useParams } from 'react-router'
import { useApi } from '../api/client'
import { tenantApi, useAccess, useTenantId } from '../api/hooks'
import type { Project, Workspace } from '../api/types'
import { EmptyState, PageHeader, QueryState, StatusBadge } from '../components/common'
import { formatDateTime, useActionMutation } from '../components/helpers'
import { NamedEntityModal, type NamedEntityValues } from '../components/NamedEntityModal'

export function WorkspaceDetailPage() {
  const tenantId = useTenantId()
  const { workspaceId = '' } = useParams()
  const api = useApi()
  const { permissions } = useAccess(tenantId)
  const [editingWorkspace, setEditingWorkspace] = useState(false)
  const [creatingProject, setCreatingProject] = useState(false)
  const [editingProject, setEditingProject] = useState<Project | null>(null)

  const workspace = useQuery({
    queryKey: ['tenant', tenantId, 'workspaces', workspaceId],
    queryFn: () => api.get<Workspace>(tenantApi(tenantId, `/workspaces/${workspaceId}`)),
  })
  const projects = useQuery({
    queryKey: ['tenant', tenantId, 'workspaces', workspaceId, 'projects'],
    queryFn: () => api.get<Project[]>(tenantApi(tenantId, `/workspaces/${workspaceId}/projects`)),
    enabled: permissions.can('project:read', workspaceId),
  })
  const invalidate = [['tenant', tenantId]]

  const updateWorkspace = useActionMutation({
    action: (values: NamedEntityValues) =>
      api.patch<Workspace>(tenantApi(tenantId, `/workspaces/${workspaceId}`), { ...values, version: workspace.data?.version }),
    invalidate,
    successMessage: 'Workspace saved',
    onSuccess: () => setEditingWorkspace(false),
  })
  const createProject = useActionMutation({
    action: (values: NamedEntityValues) =>
      api.post<Project>(tenantApi(tenantId, `/workspaces/${workspaceId}/projects`), { name: values.name, description: values.description }),
    invalidate,
    successMessage: (p) => `Project "${p.name}" created`,
    onSuccess: () => setCreatingProject(false),
  })
  const updateProject = useActionMutation({
    action: (values: NamedEntityValues) =>
      api.patch<Project>(tenantApi(tenantId, `/projects/${editingProject?.id}`), { ...values, version: editingProject?.version }),
    invalidate,
    successMessage: 'Project saved',
    onSuccess: () => setEditingProject(null),
  })

  const canManageWorkspace = permissions.can('workspace:manage', workspaceId)
  const canManageProjects = permissions.can('project:manage', workspaceId)

  return (
    <QueryState query={workspace}>
      {(w) => (
        <>
          <Breadcrumbs mb="sm">
            <Anchor component={Link} to={`/t/${tenantId}/workspaces`} size="sm">
              Workspaces
            </Anchor>
            <Text size="sm">{w.name}</Text>
          </Breadcrumbs>
          <PageHeader
            title={w.name}
            description={w.description || undefined}
            actions={
              <>
                <StatusBadge value={w.status} />
                {canManageWorkspace && (
                  <Button variant="default" onClick={() => setEditingWorkspace(true)}>
                    Edit workspace
                  </Button>
                )}
                {canManageProjects && w.status === 'ACTIVE' && <Button onClick={() => setCreatingProject(true)}>New project</Button>}
              </>
            }
          />
          {permissions.canAnywhere('automation:read') && (
            <Anchor component={Link} to={`/t/${tenantId}/automations?workspaceId=${w.id}`} size="sm" mb="md" display="block">
              View automations in this workspace ({w.automationCount})
            </Anchor>
          )}
          {!permissions.can('project:read', workspaceId) ? (
            <EmptyState>You do not have permission to view projects in this workspace.</EmptyState>
          ) : (
            <QueryState query={projects}>
              {(items) =>
                items.length === 0 ? (
                  <EmptyState>No projects in this workspace yet.</EmptyState>
                ) : (
                  <Table.ScrollContainer minWidth={600}>
                    <Table striped>
                      <Table.Thead>
                        <Table.Tr>
                          <Table.Th>Project</Table.Th>
                          <Table.Th>Automations</Table.Th>
                          <Table.Th>Status</Table.Th>
                          <Table.Th>Updated</Table.Th>
                          <Table.Th />
                        </Table.Tr>
                      </Table.Thead>
                      <Table.Tbody>
                        {items.map((p) => (
                          <Table.Tr key={p.id}>
                            <Table.Td>
                              <Anchor component={Link} to={`/t/${tenantId}/automations?workspaceId=${w.id}&projectId=${p.id}`}>
                                {p.name}
                              </Anchor>
                              {p.description && (
                                <Text size="xs" c="dimmed" lineClamp={1}>
                                  {p.description}
                                </Text>
                              )}
                            </Table.Td>
                            <Table.Td>{p.automationCount}</Table.Td>
                            <Table.Td>
                              <StatusBadge value={p.status} />
                            </Table.Td>
                            <Table.Td>{formatDateTime(p.updatedAt)}</Table.Td>
                            <Table.Td>
                              {canManageProjects && (
                                <Group justify="flex-end">
                                  <ActionIcon variant="subtle" aria-label={`Edit ${p.name}`} onClick={() => setEditingProject(p)}>
                                    <IconPencil size={16} />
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
          )}
          <NamedEntityModal
            opened={editingWorkspace}
            onClose={() => setEditingWorkspace(false)}
            title="Edit workspace"
            initial={w}
            showStatus
            submitting={updateWorkspace.isPending}
            onSubmit={(values) => updateWorkspace.mutate(values)}
          />
          <NamedEntityModal
            opened={creatingProject}
            onClose={() => setCreatingProject(false)}
            title="New project"
            submitting={createProject.isPending}
            onSubmit={(values) => createProject.mutate(values)}
          />
          <NamedEntityModal
            opened={editingProject !== null}
            onClose={() => setEditingProject(null)}
            title="Edit project"
            initial={editingProject ?? undefined}
            showStatus
            submitting={updateProject.isPending}
            onSubmit={(values) => updateProject.mutate(values)}
          />
        </>
      )}
    </QueryState>
  )
}
