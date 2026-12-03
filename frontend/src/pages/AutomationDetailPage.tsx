import { Alert, Anchor, Badge, Breadcrumbs, Button, Card, Group, Modal, SimpleGrid, Stack, Table, Text, Textarea, Title } from '@mantine/core'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { Link, useParams } from 'react-router'
import { useApi } from '../api/client'
import { tenantApi, useAccess, useTenantId } from '../api/hooks'
import type { Automation, AutomationVersion, Member, Page } from '../api/types'
import { AutomationForm, type AutomationFormValues } from '../components/AutomationForm'
import { EmptyState, PageHeader, QueryState, StatusBadge } from '../components/common'
import { formatDateTime, useActionMutation } from '../components/helpers'

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div>
      <Text size="xs" c="dimmed">
        {label}
      </Text>
      <Text size="sm" component="div">
        {children}
      </Text>
    </div>
  )
}

export function AutomationDetailPage() {
  const tenantId = useTenantId()
  const { automationId = '' } = useParams()
  const api = useApi()
  const { permissions } = useAccess(tenantId)
  const [editing, setEditing] = useState(false)
  const [registering, setRegistering] = useState(false)
  const [notes, setNotes] = useState('')

  const automation = useQuery({
    queryKey: ['tenant', tenantId, 'automations', automationId],
    queryFn: () => api.get<Automation>(tenantApi(tenantId, `/automations/${automationId}`)),
  })
  const versions = useQuery({
    queryKey: ['tenant', tenantId, 'automations', automationId, 'versions'],
    queryFn: () => api.get<AutomationVersion[]>(tenantApi(tenantId, `/automations/${automationId}/versions`)),
  })
  const members = useQuery({
    queryKey: ['tenant', tenantId, 'members', 'all'],
    queryFn: () => api.get<Page<Member>>(tenantApi(tenantId, '/members?size=200')),
    enabled: permissions.can('user:read'),
  })
  const invalidate = [['tenant', tenantId]]

  const update = useActionMutation({
    action: (values: AutomationFormValues) =>
      api.patch<Automation>(tenantApi(tenantId, `/automations/${automationId}`), { ...values, version: automation.data?.version }),
    invalidate,
    successMessage: 'Automation saved',
    onSuccess: () => setEditing(false),
  })
  const register = useActionMutation({
    action: () => api.post<AutomationVersion>(tenantApi(tenantId, `/automations/${automationId}/versions`), { changeNotes: notes }),
    invalidate,
    successMessage: (v) => `Version ${v.versionNumber} registered`,
    onSuccess: () => {
      setRegistering(false)
      setNotes('')
    },
  })
  const retire = useActionMutation({
    action: (versionId: string) =>
      api.post<AutomationVersion>(tenantApi(tenantId, `/automations/${automationId}/versions/${versionId}/retire`)),
    invalidate,
    successMessage: (v) => `Version ${v.versionNumber} retired`,
  })

  return (
    <QueryState query={automation}>
      {(a) => {
        const canManage = permissions.can('automation:manage', a.workspaceId)
        return (
          <>
            <Breadcrumbs mb="sm">
              <Anchor component={Link} to={`/t/${tenantId}/automations`} size="sm">
                Automations
              </Anchor>
              <Text size="sm">{a.name}</Text>
            </Breadcrumbs>
            <PageHeader
              title={a.name}
              actions={
                <>
                  <StatusBadge value={a.status} />
                  {canManage && (
                    <Button variant="default" onClick={() => setEditing(true)}>
                      Edit
                    </Button>
                  )}
                </>
              }
            />
            <Stack gap="lg">
              <Card withBorder padding="lg">
                <SimpleGrid cols={{ base: 1, sm: 2, md: 3 }} spacing="md">
                  <Field label="Workspace">
                    <Anchor component={Link} to={`/t/${tenantId}/workspaces/${a.workspaceId}`} inherit>
                      {a.workspaceName}
                    </Anchor>
                  </Field>
                  <Field label="Project">{a.projectName}</Field>
                  <Field label="Criticality">
                    <StatusBadge value={a.criticality} />
                  </Field>
                  <Field label="Business process">{a.businessProcess || '—'}</Field>
                  <Field label="Owner">{a.ownerEmail ?? '—'}</Field>
                  <Field label="Tags">
                    {a.tags.length === 0
                      ? '—'
                      : a.tags.map((tag) => (
                          <Badge key={tag} size="sm" variant="outline" mr={4}>
                            {tag}
                          </Badge>
                        ))}
                  </Field>
                  <Field label="Created">{formatDateTime(a.createdAt)}</Field>
                  <Field label="Last updated">{formatDateTime(a.updatedAt)}</Field>
                </SimpleGrid>
                {a.description && (
                  <Text size="sm" mt="md" style={{ whiteSpace: 'pre-wrap' }}>
                    {a.description}
                  </Text>
                )}
              </Card>

              <div>
                <Group justify="space-between" mb="sm">
                  <Title order={4}>Version registry</Title>
                  {canManage && a.status === 'ACTIVE' && (
                    <Button size="xs" onClick={() => setRegistering(true)}>
                      Register version
                    </Button>
                  )}
                </Group>
                <Alert color="gray" variant="light" mb="sm">
                  Versions are registry records in this release. Workflow definitions and publishing are added with Studio (Phase 2).
                </Alert>
                <QueryState query={versions}>
                  {(items) =>
                    items.length === 0 ? (
                      <EmptyState>No versions registered.</EmptyState>
                    ) : (
                      <Table.ScrollContainer minWidth={600}>
                        <Table striped>
                          <Table.Thead>
                            <Table.Tr>
                              <Table.Th>Version</Table.Th>
                              <Table.Th>Status</Table.Th>
                              <Table.Th>Change notes</Table.Th>
                              <Table.Th>Registered</Table.Th>
                              <Table.Th />
                            </Table.Tr>
                          </Table.Thead>
                          <Table.Tbody>
                            {items.map((v) => (
                              <Table.Tr key={v.id}>
                                <Table.Td>v{v.versionNumber}</Table.Td>
                                <Table.Td>
                                  <StatusBadge value={v.status} />
                                </Table.Td>
                                <Table.Td>{v.changeNotes || '—'}</Table.Td>
                                <Table.Td>
                                  <Text size="sm">{formatDateTime(v.createdAt)}</Text>
                                  <Text size="xs" c="dimmed">
                                    {v.createdByEmail}
                                  </Text>
                                </Table.Td>
                                <Table.Td>
                                  {canManage && v.status !== 'RETIRED' && (
                                    <Button
                                      size="xs"
                                      variant="subtle"
                                      color="red"
                                      loading={retire.isPending && retire.variables === v.id}
                                      onClick={() => retire.mutate(v.id)}
                                    >
                                      Retire
                                    </Button>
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
              </div>
              {permissions.can('audit:read') && (
                <Anchor component={Link} to={`/t/${tenantId}/audit?resourceType=automation&resourceId=${a.id}`} size="sm">
                  View audit history for this automation
                </Anchor>
              )}
            </Stack>

            <Modal opened={editing} onClose={() => setEditing(false)} title="Edit automation" size="lg">
              <AutomationForm
                initial={{
                  name: a.name,
                  description: a.description,
                  businessProcess: a.businessProcess,
                  criticality: a.criticality,
                  ownerUserId: a.ownerUserId,
                  tags: a.tags,
                  status: a.status,
                }}
                members={members.data?.items}
                showStatus
                submitting={update.isPending}
                onCancel={() => setEditing(false)}
                onSubmit={(values) => update.mutate(values)}
              />
            </Modal>
            <Modal opened={registering} onClose={() => setRegistering(false)} title="Register version">
              <Stack>
                <Textarea
                  label="Change notes"
                  autosize
                  minRows={3}
                  maxLength={4000}
                  data-autofocus
                  value={notes}
                  onChange={(e) => setNotes(e.currentTarget.value)}
                />
                <Group justify="flex-end">
                  <Button variant="default" onClick={() => setRegistering(false)}>
                    Cancel
                  </Button>
                  <Button loading={register.isPending} onClick={() => register.mutate(undefined)}>
                    Register
                  </Button>
                </Group>
              </Stack>
            </Modal>
          </>
        )
      }}
    </QueryState>
  )
}
