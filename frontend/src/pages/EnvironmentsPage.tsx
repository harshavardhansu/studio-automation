import { ActionIcon, Button, Group, Select, Table, Text } from '@mantine/core'
import { IconPencil } from '@tabler/icons-react'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { useApi } from '../api/client'
import { tenantApi, useAccess, useTenantId } from '../api/hooks'
import type { Environment, EnvironmentType } from '../api/types'
import { EmptyState, PageHeader, QueryState, StatusBadge } from '../components/common'
import { formatDateTime, useActionMutation } from '../components/helpers'
import { NamedEntityModal, type NamedEntityValues } from '../components/NamedEntityModal'

export function EnvironmentsPage() {
  const tenantId = useTenantId()
  const api = useApi()
  const { permissions } = useAccess(tenantId)
  const [creating, setCreating] = useState(false)
  const [type, setType] = useState<EnvironmentType>('DEVELOPMENT')
  const [editing, setEditing] = useState<Environment | null>(null)

  const environments = useQuery({
    queryKey: ['tenant', tenantId, 'environments'],
    queryFn: () => api.get<Environment[]>(tenantApi(tenantId, '/environments')),
  })
  const invalidate = [['tenant', tenantId]]
  const create = useActionMutation({
    action: (values: NamedEntityValues) =>
      api.post<Environment>(tenantApi(tenantId, '/environments'), { name: values.name, description: values.description, type }),
    invalidate,
    successMessage: (e) => `Environment "${e.name}" created`,
    onSuccess: () => setCreating(false),
  })
  const update = useActionMutation({
    action: (values: NamedEntityValues) =>
      api.patch<Environment>(tenantApi(tenantId, `/environments/${editing?.id}`), { ...values, version: editing?.version }),
    invalidate,
    successMessage: 'Environment saved',
    onSuccess: () => setEditing(null),
  })
  const canManage = permissions.can('environment:manage')

  return (
    <>
      <PageHeader
        title="Environments"
        description="Deployment targets for automations. The type is fixed once created."
        actions={canManage && <Button onClick={() => setCreating(true)}>New environment</Button>}
      />
      <QueryState query={environments}>
        {(items) =>
          items.length === 0 ? (
            <EmptyState>No environments defined yet.</EmptyState>
          ) : (
            <Table.ScrollContainer minWidth={600}>
              <Table striped>
                <Table.Thead>
                  <Table.Tr>
                    <Table.Th>Name</Table.Th>
                    <Table.Th>Type</Table.Th>
                    <Table.Th>Status</Table.Th>
                    <Table.Th>Updated</Table.Th>
                    <Table.Th />
                  </Table.Tr>
                </Table.Thead>
                <Table.Tbody>
                  {items.map((env) => (
                    <Table.Tr key={env.id}>
                      <Table.Td>
                        <Text size="sm" fw={500}>
                          {env.name}
                        </Text>
                        {env.description && (
                          <Text size="xs" c="dimmed">
                            {env.description}
                          </Text>
                        )}
                      </Table.Td>
                      <Table.Td>
                        <StatusBadge value={env.type} />
                      </Table.Td>
                      <Table.Td>
                        <StatusBadge value={env.status} />
                      </Table.Td>
                      <Table.Td>{formatDateTime(env.updatedAt)}</Table.Td>
                      <Table.Td>
                        {canManage && (
                          <Group justify="flex-end">
                            <ActionIcon variant="subtle" aria-label={`Edit ${env.name}`} onClick={() => setEditing(env)}>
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
      <NamedEntityModal
        opened={creating}
        onClose={() => setCreating(false)}
        title="New environment"
        submitting={create.isPending}
        onSubmit={(values) => create.mutate(values)}
      >
        <Select
          label="Type"
          data={['DEVELOPMENT', 'TEST', 'STAGING', 'PRODUCTION']}
          value={type}
          onChange={(value) => value && setType(value as EnvironmentType)}
          allowDeselect={false}
        />
      </NamedEntityModal>
      <NamedEntityModal
        opened={editing !== null}
        onClose={() => setEditing(null)}
        title="Edit environment"
        initial={editing ?? undefined}
        showStatus
        submitting={update.isPending}
        onSubmit={(values) => update.mutate(values)}
      />
    </>
  )
}
