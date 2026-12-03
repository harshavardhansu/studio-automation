import {
  ActionIcon,
  Badge,
  Button,
  Checkbox,
  Group,
  Modal,
  SegmentedControl,
  Select,
  Stack,
  Table,
  Tabs,
  Text,
  TextInput,
  Textarea,
} from '@mantine/core'
import { IconTrash } from '@tabler/icons-react'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { useApi } from '../api/client'
import { tenantApi, useAccess, useTenantId } from '../api/hooks'
import type { Group as UserGroup, GroupMember, Member, Page, PermissionInfo, Role, RoleAssignment, Workspace } from '../api/types'
import { EmptyState, PageHeader, QueryState, StatusBadge } from '../components/common'
import { formatDateTime, useActionMutation } from '../components/helpers'

export function AccessPage() {
  const tenantId = useTenantId()
  const { permissions } = useAccess(tenantId)
  const canUsers = permissions.can('user:read')
  const canRoles = permissions.can('role:read')
  return (
    <>
      <PageHeader title="Users & access" description="Who can access this tenant, and what they are allowed to do." />
      {/* Remount when permissions load so the first visible tab is selected. */}
      <Tabs key={canUsers ? 'users' : 'roles-only'} defaultValue={canUsers ? 'members' : 'roles'} keepMounted={false}>
        <Tabs.List mb="md">
          {canUsers && <Tabs.Tab value="members">Members</Tabs.Tab>}
          {canUsers && <Tabs.Tab value="groups">Groups</Tabs.Tab>}
          {canRoles && <Tabs.Tab value="assignments">Role assignments</Tabs.Tab>}
          {canRoles && <Tabs.Tab value="roles">Roles</Tabs.Tab>}
        </Tabs.List>
        <Tabs.Panel value="members">
          <MembersTab tenantId={tenantId} canManage={permissions.can('user:manage')} />
        </Tabs.Panel>
        <Tabs.Panel value="groups">
          <GroupsTab tenantId={tenantId} canManage={permissions.can('user:manage')} />
        </Tabs.Panel>
        <Tabs.Panel value="assignments">
          <AssignmentsTab tenantId={tenantId} canManage={permissions.can('role:manage')} />
        </Tabs.Panel>
        <Tabs.Panel value="roles">
          <RolesTab tenantId={tenantId} canManage={permissions.can('role:manage')} />
        </Tabs.Panel>
      </Tabs>
    </>
  )
}

function useMembers(tenantId: string, enabled = true) {
  const api = useApi()
  return useQuery({
    queryKey: ['tenant', tenantId, 'members', 'all'],
    queryFn: () => api.get<Page<Member>>(tenantApi(tenantId, '/members?size=200')),
    enabled,
  })
}

function MembersTab({ tenantId, canManage }: { tenantId: string; canManage: boolean }) {
  const api = useApi()
  const members = useMembers(tenantId)
  const [adding, setAdding] = useState(false)
  const [email, setEmail] = useState('')
  const [displayName, setDisplayName] = useState('')
  const add = useActionMutation({
    action: () => api.post<Member>(tenantApi(tenantId, '/members'), { email, displayName }),
    invalidate: [['tenant', tenantId]],
    successMessage: (m) => `${m.email} can now sign in to this tenant`,
    onSuccess: () => {
      setAdding(false)
      setEmail('')
      setDisplayName('')
    },
  })
  const setStatus = useActionMutation({
    action: (m: Member) =>
      api.patch<Member>(tenantApi(tenantId, `/members/${m.userId}`), { status: m.membershipStatus === 'ACTIVE' ? 'DISABLED' : 'ACTIVE' }),
    invalidate: [['tenant', tenantId]],
    successMessage: (m) => `${m.email} is now ${m.membershipStatus.toLowerCase()}`,
  })

  return (
    <>
      {canManage && (
        <Group justify="flex-end" mb="sm">
          <Button onClick={() => setAdding(true)}>Add member</Button>
        </Group>
      )}
      <QueryState query={members}>
        {(page) => (
          <Table.ScrollContainer minWidth={700}>
            <Table striped>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Name</Table.Th>
                  <Table.Th>Account</Table.Th>
                  <Table.Th>Tenant access</Table.Th>
                  <Table.Th>Last sign-in</Table.Th>
                  <Table.Th />
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {page.items.map((m) => (
                  <Table.Tr key={m.userId}>
                    <Table.Td>
                      <Text size="sm">{m.displayName}</Text>
                      <Text size="xs" c="dimmed">
                        {m.email}
                      </Text>
                    </Table.Td>
                    <Table.Td>
                      <StatusBadge value={m.userStatus} />
                    </Table.Td>
                    <Table.Td>
                      <StatusBadge value={m.membershipStatus} />
                    </Table.Td>
                    <Table.Td>{formatDateTime(m.lastSignInAt)}</Table.Td>
                    <Table.Td>
                      {canManage && (
                        <Button
                          size="xs"
                          variant="subtle"
                          color={m.membershipStatus === 'ACTIVE' ? 'red' : 'green'}
                          loading={setStatus.isPending && setStatus.variables?.userId === m.userId}
                          onClick={() => setStatus.mutate(m)}
                        >
                          {m.membershipStatus === 'ACTIVE' ? 'Disable' : 'Enable'}
                        </Button>
                      )}
                    </Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          </Table.ScrollContainer>
        )}
      </QueryState>
      <Text size="xs" c="dimmed" mt="sm">
        A member signs in with their organization identity. PENDING means they have not signed in yet.
      </Text>
      <Modal opened={adding} onClose={() => setAdding(false)} title="Add member">
        <form
          onSubmit={(e) => {
            e.preventDefault()
            add.mutate(undefined)
          }}
        >
          <Stack>
            <TextInput label="Email" type="email" required value={email} onChange={(e) => setEmail(e.currentTarget.value)} />
            <TextInput label="Display name" required value={displayName} onChange={(e) => setDisplayName(e.currentTarget.value)} />
            <Text size="xs" c="dimmed">
              The person gets access when they sign in with this verified email. Grant a role afterwards under Role assignments.
            </Text>
            <Group justify="flex-end">
              <Button variant="default" onClick={() => setAdding(false)}>
                Cancel
              </Button>
              <Button type="submit" loading={add.isPending} disabled={!email || !displayName}>
                Add
              </Button>
            </Group>
          </Stack>
        </form>
      </Modal>
    </>
  )
}

function GroupsTab({ tenantId, canManage }: { tenantId: string; canManage: boolean }) {
  const api = useApi()
  const groups = useQuery({
    queryKey: ['tenant', tenantId, 'groups'],
    queryFn: () => api.get<UserGroup[]>(tenantApi(tenantId, '/groups')),
  })
  const members = useMembers(tenantId)
  const [selected, setSelected] = useState<UserGroup | null>(null)
  const [creating, setCreating] = useState(false)
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [newMember, setNewMember] = useState<string | null>(null)
  const groupMembers = useQuery({
    queryKey: ['tenant', tenantId, 'groups', selected?.id, 'members'],
    queryFn: () => api.get<GroupMember[]>(tenantApi(tenantId, `/groups/${selected?.id}/members`)),
    enabled: selected !== null,
  })
  const invalidate = [['tenant', tenantId]]
  const create = useActionMutation({
    action: () => api.post<UserGroup>(tenantApi(tenantId, '/groups'), { name, description }),
    invalidate,
    successMessage: (g) => `Group "${g.name}" created`,
    onSuccess: () => {
      setCreating(false)
      setName('')
      setDescription('')
    },
  })
  const remove = useActionMutation({
    action: (g: UserGroup) => api.del(tenantApi(tenantId, `/groups/${g.id}`)),
    invalidate,
    successMessage: 'Group deleted',
  })
  const addMember = useActionMutation({
    action: () => api.put<void>(tenantApi(tenantId, `/groups/${selected?.id}/members/${newMember}`)),
    invalidate,
    successMessage: 'Member added to group',
    onSuccess: () => setNewMember(null),
  })
  const removeMember = useActionMutation({
    action: (userId: string) => api.del(tenantApi(tenantId, `/groups/${selected?.id}/members/${userId}`)),
    invalidate,
    successMessage: 'Member removed from group',
  })

  return (
    <>
      {canManage && (
        <Group justify="flex-end" mb="sm">
          <Button onClick={() => setCreating(true)}>New group</Button>
        </Group>
      )}
      <QueryState query={groups}>
        {(items) =>
          items.length === 0 ? (
            <EmptyState>No groups yet. Groups let you assign roles to many members at once.</EmptyState>
          ) : (
            <Table striped highlightOnHover>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Group</Table.Th>
                  <Table.Th>Members</Table.Th>
                  <Table.Th />
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {items.map((g) => (
                  <Table.Tr key={g.id} style={{ cursor: 'pointer' }} onClick={() => setSelected(g)}>
                    <Table.Td>
                      <Text size="sm">{g.name}</Text>
                      {g.description && (
                        <Text size="xs" c="dimmed">
                          {g.description}
                        </Text>
                      )}
                    </Table.Td>
                    <Table.Td>{g.memberCount}</Table.Td>
                    <Table.Td>
                      {canManage && (
                        <Group justify="flex-end">
                          <ActionIcon
                            variant="subtle"
                            color="red"
                            aria-label={`Delete ${g.name}`}
                            onClick={(e) => {
                              e.stopPropagation()
                              if (window.confirm(`Delete group "${g.name}"? Its role assignments are removed too.`)) remove.mutate(g)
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
          )
        }
      </QueryState>
      <Modal opened={creating} onClose={() => setCreating(false)} title="New group">
        <Stack>
          <TextInput label="Name" required value={name} onChange={(e) => setName(e.currentTarget.value)} />
          <Textarea label="Description" value={description} onChange={(e) => setDescription(e.currentTarget.value)} />
          <Group justify="flex-end">
            <Button variant="default" onClick={() => setCreating(false)}>
              Cancel
            </Button>
            <Button loading={create.isPending} disabled={!name.trim()} onClick={() => create.mutate(undefined)}>
              Create
            </Button>
          </Group>
        </Stack>
      </Modal>
      <Modal opened={selected !== null} onClose={() => setSelected(null)} title={`Group: ${selected?.name ?? ''}`} size="lg">
        <QueryState query={groupMembers}>
          {(items) => (
            <Stack>
              {items.length === 0 && <EmptyState>No members in this group.</EmptyState>}
              {items.map((m) => (
                <Group key={m.userId} justify="space-between">
                  <div>
                    <Text size="sm">{m.displayName}</Text>
                    <Text size="xs" c="dimmed">
                      {m.email}
                    </Text>
                  </div>
                  {canManage && (
                    <Button size="xs" variant="subtle" color="red" onClick={() => removeMember.mutate(m.userId)}>
                      Remove
                    </Button>
                  )}
                </Group>
              ))}
              {canManage && (
                <Group align="flex-end">
                  <Select
                    label="Add member"
                    searchable
                    style={{ flex: 1 }}
                    data={(members.data?.items ?? [])
                      .filter((m) => !items.some((gm) => gm.userId === m.userId))
                      .map((m) => ({ value: m.userId, label: `${m.displayName} (${m.email})` }))}
                    value={newMember}
                    onChange={setNewMember}
                  />
                  <Button disabled={!newMember} loading={addMember.isPending} onClick={() => addMember.mutate(undefined)}>
                    Add
                  </Button>
                </Group>
              )}
            </Stack>
          )}
        </QueryState>
      </Modal>
    </>
  )
}

function AssignmentsTab({ tenantId, canManage }: { tenantId: string; canManage: boolean }) {
  const api = useApi()
  const { permissions } = useAccess(tenantId)
  const assignments = useQuery({
    queryKey: ['tenant', tenantId, 'role-assignments'],
    queryFn: () => api.get<RoleAssignment[]>(tenantApi(tenantId, '/role-assignments')),
  })
  const roles = useQuery({ queryKey: ['tenant', tenantId, 'roles'], queryFn: () => api.get<Role[]>(tenantApi(tenantId, '/roles')) })
  const workspaces = useQuery({
    queryKey: ['tenant', tenantId, 'workspaces'],
    queryFn: () => api.get<Workspace[]>(tenantApi(tenantId, '/workspaces')),
  })
  const members = useMembers(tenantId, permissions.can('user:read'))
  const groups = useQuery({
    queryKey: ['tenant', tenantId, 'groups'],
    queryFn: () => api.get<UserGroup[]>(tenantApi(tenantId, '/groups')),
    enabled: permissions.can('user:read'),
  })
  const [assigning, setAssigning] = useState(false)
  const [principalType, setPrincipalType] = useState<'user' | 'group'>('user')
  const [principal, setPrincipal] = useState<string | null>(null)
  const [roleId, setRoleId] = useState<string | null>(null)
  const [workspaceId, setWorkspaceId] = useState<string | null>(null)
  const invalidate = [['tenant', tenantId]]
  const assign = useActionMutation({
    action: () =>
      api.post<RoleAssignment>(tenantApi(tenantId, '/role-assignments'), {
        roleId,
        userId: principalType === 'user' ? principal : null,
        groupId: principalType === 'group' ? principal : null,
        workspaceId,
      }),
    invalidate,
    successMessage: (a) => `${a.roleName} assigned`,
    onSuccess: () => {
      setAssigning(false)
      setPrincipal(null)
      setRoleId(null)
      setWorkspaceId(null)
    },
  })
  const unassign = useActionMutation({
    action: (a: RoleAssignment) => api.del(tenantApi(tenantId, `/role-assignments/${a.id}`)),
    invalidate,
    successMessage: 'Role assignment removed',
  })
  const workspaceName = (id: string | null) =>
    id === null ? 'Whole tenant' : (workspaces.data?.find((w) => w.id === id)?.name ?? 'Workspace (not visible to you)')

  return (
    <>
      {canManage && (
        <Group justify="flex-end" mb="sm">
          <Button onClick={() => setAssigning(true)}>Assign role</Button>
        </Group>
      )}
      <QueryState query={assignments}>
        {(items) => (
          <Table.ScrollContainer minWidth={640}>
            <Table striped>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Role</Table.Th>
                  <Table.Th>Granted to</Table.Th>
                  <Table.Th>Scope</Table.Th>
                  <Table.Th>Since</Table.Th>
                  <Table.Th />
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {items.map((a) => (
                  <Table.Tr key={a.id}>
                    <Table.Td>{a.roleName}</Table.Td>
                    <Table.Td>{a.userEmail ?? <Badge variant="outline">Group: {a.groupName}</Badge>}</Table.Td>
                    <Table.Td>{workspaceName(a.workspaceId)}</Table.Td>
                    <Table.Td>{formatDateTime(a.createdAt)}</Table.Td>
                    <Table.Td>
                      {canManage && (
                        <Group justify="flex-end">
                          <ActionIcon
                            variant="subtle"
                            color="red"
                            aria-label="Remove assignment"
                            onClick={() => {
                              if (window.confirm(`Remove ${a.roleName} from ${a.userEmail ?? a.groupName}?`)) unassign.mutate(a)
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
        )}
      </QueryState>
      <Modal opened={assigning} onClose={() => setAssigning(false)} title="Assign role">
        <Stack>
          <SegmentedControl
            data={[
              { value: 'user', label: 'Member' },
              { value: 'group', label: 'Group' },
            ]}
            value={principalType}
            onChange={(value) => {
              setPrincipalType(value as 'user' | 'group')
              setPrincipal(null)
            }}
          />
          <Select
            label={principalType === 'user' ? 'Member' : 'Group'}
            required
            searchable
            data={
              principalType === 'user'
                ? (members.data?.items ?? []).map((m) => ({ value: m.userId, label: `${m.displayName} (${m.email})` }))
                : (groups.data ?? []).map((g) => ({ value: g.id, label: g.name }))
            }
            value={principal}
            onChange={setPrincipal}
          />
          <Select
            label="Role"
            required
            data={(roles.data ?? []).map((r) => ({ value: r.id, label: r.name }))}
            value={roleId}
            onChange={setRoleId}
          />
          <Select
            label="Scope"
            placeholder="Whole tenant"
            clearable
            data={(workspaces.data ?? []).map((w) => ({ value: w.id, label: `Workspace: ${w.name}` }))}
            value={workspaceId}
            onChange={setWorkspaceId}
            description="For a single workspace, only the role's workspace-level permissions apply."
          />
          <Group justify="flex-end">
            <Button variant="default" onClick={() => setAssigning(false)}>
              Cancel
            </Button>
            <Button loading={assign.isPending} disabled={!principal || !roleId} onClick={() => assign.mutate(undefined)}>
              Assign
            </Button>
          </Group>
        </Stack>
      </Modal>
    </>
  )
}

function RolesTab({ tenantId, canManage }: { tenantId: string; canManage: boolean }) {
  const api = useApi()
  const roles = useQuery({ queryKey: ['tenant', tenantId, 'roles'], queryFn: () => api.get<Role[]>(tenantApi(tenantId, '/roles')) })
  const catalog = useQuery({
    queryKey: ['tenant', tenantId, 'permissions'],
    queryFn: () => api.get<PermissionInfo[]>(tenantApi(tenantId, '/permissions')),
  })
  const [editing, setEditing] = useState<Role | 'new' | null>(null)
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [selected, setSelected] = useState<string[]>([])
  const invalidate = [['tenant', tenantId]]
  const save = useActionMutation({
    action: () =>
      editing === 'new'
        ? api.post<Role>(tenantApi(tenantId, '/roles'), { name, description, permissions: selected })
        : api.put<Role>(tenantApi(tenantId, `/roles/${(editing as Role).id}`), {
            name,
            description,
            permissions: selected,
            version: (editing as Role).version,
          }),
    invalidate,
    successMessage: (r) => `Role "${r.name}" saved`,
    onSuccess: () => setEditing(null),
  })
  const remove = useActionMutation({
    action: (r: Role) => api.del(tenantApi(tenantId, `/roles/${r.id}`)),
    invalidate,
    successMessage: 'Role deleted',
  })
  const open = (role: Role | 'new') => {
    setEditing(role)
    setName(role === 'new' ? '' : role.name)
    setDescription(role === 'new' ? '' : role.description)
    setSelected(role === 'new' ? [] : role.permissions)
  }

  return (
    <>
      {canManage && (
        <Group justify="flex-end" mb="sm">
          <Button onClick={() => open('new')}>New custom role</Button>
        </Group>
      )}
      <QueryState query={roles}>
        {(items) => (
          <Table.ScrollContainer minWidth={700}>
            <Table striped>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Role</Table.Th>
                  <Table.Th>Permissions</Table.Th>
                  <Table.Th />
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {items.map((r) => (
                  <Table.Tr key={r.id}>
                    <Table.Td>
                      <Group gap={6}>
                        <Text size="sm" fw={500}>
                          {r.name}
                        </Text>
                        {r.system && (
                          <Badge size="xs" variant="light">
                            Built-in
                          </Badge>
                        )}
                      </Group>
                      <Text size="xs" c="dimmed">
                        {r.description}
                      </Text>
                    </Table.Td>
                    <Table.Td>
                      <Group gap={4}>
                        {r.permissions.map((code) => (
                          <Badge key={code} size="xs" variant="outline" tt="none">
                            {code}
                          </Badge>
                        ))}
                      </Group>
                    </Table.Td>
                    <Table.Td>
                      {canManage && !r.system && (
                        <Group gap={4} justify="flex-end" wrap="nowrap">
                          <Button size="xs" variant="subtle" onClick={() => open(r)}>
                            Edit
                          </Button>
                          <ActionIcon
                            variant="subtle"
                            color="red"
                            aria-label={`Delete ${r.name}`}
                            onClick={() => {
                              if (window.confirm(`Delete role "${r.name}"?`)) remove.mutate(r)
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
        )}
      </QueryState>
      <Modal opened={editing !== null} onClose={() => setEditing(null)} title={editing === 'new' ? 'New custom role' : 'Edit role'} size="lg">
        <Stack>
          <TextInput label="Name" required value={name} onChange={(e) => setName(e.currentTarget.value)} />
          <Textarea label="Description" value={description} onChange={(e) => setDescription(e.currentTarget.value)} />
          <Checkbox.Group label="Permissions" value={selected} onChange={setSelected}>
            <Stack gap={6} mt="xs">
              {(catalog.data ?? []).map((p) => (
                <Checkbox
                  key={p.code}
                  value={p.code}
                  label={`${p.code} — ${p.description}`}
                  description={p.workspaceScoped ? undefined : 'Tenant-level: effective only when assigned tenant-wide'}
                />
              ))}
            </Stack>
          </Checkbox.Group>
          <Group justify="flex-end">
            <Button variant="default" onClick={() => setEditing(null)}>
              Cancel
            </Button>
            <Button loading={save.isPending} disabled={!name.trim() || selected.length === 0} onClick={() => save.mutate(undefined)}>
              Save
            </Button>
          </Group>
        </Stack>
      </Modal>
    </>
  )
}
