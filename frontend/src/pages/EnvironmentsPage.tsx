import { Button, Group, Menu, Select, Switch, Table, Text } from '@mantine/core'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { useApi } from '../api/client'
import { tenantApi, useAccess, useTenantId } from '../api/hooks'
import type { Environment, EnvironmentType } from '../api/types'
import { EmptyState, PageHeader, QueryState, StatusBadge } from '../components/common'
import { EnvironmentRequired, EnvironmentRulesModal, StopEnvironmentModal } from '../components/EnvironmentRules'
import { formatDateTime, useActionMutation } from '../components/helpers'
import { NamedEntityModal, type NamedEntityValues } from '../components/NamedEntityModal'

export function EnvironmentsPage() {
  const tenantId = useTenantId()
  const api = useApi()
  const { permissions } = useAccess(tenantId)
  const [creating, setCreating] = useState(false)
  const [type, setType] = useState<EnvironmentType>('DEVELOPMENT')
  const [releaseRequired, setReleaseRequired] = useState<boolean | null>(null)
  const [editing, setEditing] = useState<Environment | null>(null)
  const [ruling, setRuling] = useState<Environment | null>(null)
  const [stopping, setStopping] = useState<Environment | null>(null)

  const environments = useQuery({
    queryKey: ['tenant', tenantId, 'environments'],
    queryFn: () => api.get<Environment[]>(tenantApi(tenantId, '/environments')),
  })
  const invalidate = [['tenant', tenantId]]
  const create = useActionMutation({
    action: (values: NamedEntityValues) =>
      api.post<Environment>(tenantApi(tenantId, '/environments'), { name: values.name, description: values.description, type, releaseRequired }),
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
  const resume = useActionMutation({
    action: (id: string) => api.post<Environment>(tenantApi(tenantId, `/environments/${id}/resume`)),
    invalidate,
    successMessage: (e) => `${e.name} is open again`,
  })
  const canManage = permissions.can('environment:manage')

  return (
    <>
      <PageHeader
        title="Environments"
        description="Where automations run, and the rules for running there. The type is fixed once created."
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
                    <Table.Th>Rules</Table.Th>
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
                        <StatusBadge value={env.stopped ? 'STOPPED' : env.status} />
                        {env.stopped && (
                          <Text size="xs" c="dimmed">
                            {env.stoppedReason}
                          </Text>
                        )}
                      </Table.Td>
                      <Table.Td>
                        <Text size="sm">
                          {env.releaseRequired ? `Released versions only, ${env.approvalsRequired} approval(s)` : 'Every version'}
                          {env.runnerRoleIds.length > 0 && `; ${env.runnerRoleIds.length} role(s)`}
                        </Text>
                      </Table.Td>
                      <Table.Td>{formatDateTime(env.updatedAt)}</Table.Td>
                      <Table.Td>
                        {canManage && (
                          <Group justify="flex-end">
                            <Menu position="bottom-end">
                              <Menu.Target>
                                <Button size="xs" variant="subtle" aria-label={`Change ${env.name}`}>
                                  Change
                                </Button>
                              </Menu.Target>
                              <Menu.Dropdown>
                                <Menu.Item onClick={() => setEditing(env)}>Name and status</Menu.Item>
                                <Menu.Item onClick={() => setRuling(env)}>Rules</Menu.Item>
                                {env.stopped ? (
                                  <Menu.Item onClick={() => resume.mutate(env.id)}>Resume</Menu.Item>
                                ) : (
                                  <Menu.Item color="red" onClick={() => setStopping(env)}>
                                    Stop new executions
                                  </Menu.Item>
                                )}
                              </Menu.Dropdown>
                            </Menu>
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
        <Switch
          label="Only released versions may run here"
          checked={releaseRequired ?? type === 'PRODUCTION'}
          onChange={(e) => setReleaseRequired(e.currentTarget.checked)}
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
      <EnvironmentRequired tenantId={tenantId} canManage={canManage} />
      {ruling && <EnvironmentRulesModal tenantId={tenantId} environment={ruling} onClose={() => setRuling(null)} />}
      {stopping && <StopEnvironmentModal tenantId={tenantId} environment={stopping} onClose={() => setStopping(null)} />}
    </>
  )
}
