import { Anchor, Button, Table, Text } from '@mantine/core'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { Link, useNavigate } from 'react-router'
import { useApi } from '../api/client'
import { tenantApi, useAccess, useTenantId } from '../api/hooks'
import type { Workspace } from '../api/types'
import { EmptyState, PageHeader, QueryState, StatusBadge } from '../components/common'
import { formatDateTime, useActionMutation } from '../components/helpers'
import { NamedEntityModal, type NamedEntityValues } from '../components/NamedEntityModal'

export function WorkspacesPage() {
  const tenantId = useTenantId()
  const api = useApi()
  const navigate = useNavigate()
  const { permissions } = useAccess(tenantId)
  const [creating, setCreating] = useState(false)
  const workspaces = useQuery({
    queryKey: ['tenant', tenantId, 'workspaces'],
    queryFn: () => api.get<Workspace[]>(tenantApi(tenantId, '/workspaces')),
  })
  const create = useActionMutation({
    action: (values: NamedEntityValues) =>
      api.post<Workspace>(tenantApi(tenantId, '/workspaces'), { name: values.name, description: values.description }),
    invalidate: [['tenant', tenantId]],
    successMessage: (w) => `Workspace "${w.name}" created`,
    onSuccess: (w) => {
      setCreating(false)
      navigate(`/t/${tenantId}/workspaces/${w.id}`)
    },
  })

  return (
    <>
      <PageHeader
        title="Workspaces"
        description="Workspaces group projects and automations and are the unit for granting access."
        actions={permissions.can('workspace:manage') && <Button onClick={() => setCreating(true)}>New workspace</Button>}
      />
      <QueryState query={workspaces}>
        {(items) =>
          items.length === 0 ? (
            <EmptyState>No workspaces you can access yet.</EmptyState>
          ) : (
            <Table.ScrollContainer minWidth={640}>
              <Table striped highlightOnHover>
                <Table.Thead>
                  <Table.Tr>
                    <Table.Th>Name</Table.Th>
                    <Table.Th>Projects</Table.Th>
                    <Table.Th>Automations</Table.Th>
                    <Table.Th>Status</Table.Th>
                    <Table.Th>Updated</Table.Th>
                  </Table.Tr>
                </Table.Thead>
                <Table.Tbody>
                  {items.map((w) => (
                    <Table.Tr key={w.id}>
                      <Table.Td>
                        <Anchor component={Link} to={`/t/${tenantId}/workspaces/${w.id}`}>
                          {w.name}
                        </Anchor>
                        {w.description && (
                          <Text size="xs" c="dimmed" lineClamp={1}>
                            {w.description}
                          </Text>
                        )}
                      </Table.Td>
                      <Table.Td>{w.projectCount}</Table.Td>
                      <Table.Td>{w.automationCount}</Table.Td>
                      <Table.Td>
                        <StatusBadge value={w.status} />
                      </Table.Td>
                      <Table.Td>{formatDateTime(w.updatedAt)}</Table.Td>
                    </Table.Tr>
                  ))}
                </Table.Tbody>
              </Table>
            </Table.ScrollContainer>
          )
        }
      </QueryState>
      <NamedEntityModal
        opened={creating}
        onClose={() => setCreating(false)}
        title="New workspace"
        submitting={create.isPending}
        onSubmit={(values) => create.mutate(values)}
      />
    </>
  )
}
