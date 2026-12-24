import { Alert, Anchor, Button, Group, Modal, Select, Stack, Table, Tabs, Text, TextInput, Textarea } from '@mantine/core'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { Link, useNavigate } from 'react-router'
import { useApi } from '../api/client'
import { tenantApi, useAccess, useTenantId } from '../api/hooks'
import { COMPATIBILITY, type Compatibility, type CompatibilityEntry, type MigrationProject } from '../api/migration'
import type { Project, Workspace } from '../api/types'
import { EmptyState, PageHeader, QueryState, StatusBadge } from '../components/common'
import { formatDateTime, useActionMutation } from '../components/helpers'
import { CompatibilityBadge } from '../components/migration'

function NewProject({ opened, onClose }: { opened: boolean; onClose: () => void }) {
  const tenantId = useTenantId()
  const api = useApi()
  const navigate = useNavigate()
  const { permissions } = useAccess(tenantId)
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [workspaceId, setWorkspaceId] = useState<string | null>(null)
  const [targetProjectId, setTargetProjectId] = useState<string | null>(null)
  const [timeZone, setTimeZone] = useState(() => Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC')
  const workspaces = useQuery({
    queryKey: ['tenant', tenantId, 'workspaces'],
    queryFn: () => api.get<Workspace[]>(tenantApi(tenantId, '/workspaces')),
    enabled: opened,
  })
  const projects = useQuery({
    queryKey: ['tenant', tenantId, 'workspaces', workspaceId, 'projects'],
    queryFn: () => api.get<Project[]>(tenantApi(tenantId, `/workspaces/${workspaceId}/projects`)),
    enabled: opened && !!workspaceId,
  })
  const create = useActionMutation({
    action: () => api.post<MigrationProject>(tenantApi(tenantId, '/migration-projects'), { name, description, targetProjectId, timeZone }),
    invalidate: [['tenant', tenantId, 'migration-projects']],
    onSuccess: (created) => navigate(`/t/${tenantId}/migration/${created.id}`),
  })
  const usable = (workspaces.data ?? []).filter((w) => w.status === 'ACTIVE' && permissions.can('migration:manage', w.id))
  return (
    <Modal opened={opened} onClose={onClose} title="New migration project">
      <Stack>
        <TextInput label="Name" required value={name} onChange={(e) => setName(e.currentTarget.value)} maxLength={150} />
        <Textarea label="Description" autosize minRows={2} value={description} onChange={(e) => setDescription(e.currentTarget.value)} />
        <Select
          label="Workspace"
          required
          data={usable.map((w) => ({ value: w.id, label: w.name }))}
          value={workspaceId}
          onChange={(v) => {
            setWorkspaceId(v)
            setTargetProjectId(null)
          }}
        />
        <Select
          label="Project"
          required
          description="The migrated automations are created here."
          disabled={!workspaceId}
          data={(projects.data ?? []).filter((p) => p.status === 'ACTIVE').map((p) => ({ value: p.id, label: p.name }))}
          value={targetProjectId}
          onChange={setTargetProjectId}
        />
        <TextInput label="Time zone of the bots' machines" description="Dates that bots write as text follow it." value={timeZone} onChange={(e) => setTimeZone(e.currentTarget.value)} />
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button disabled={!name.trim() || !targetProjectId} loading={create.isPending} onClick={() => create.mutate(undefined)}>
            Create
          </Button>
        </Group>
      </Stack>
    </Modal>
  )
}

function Projects() {
  const tenantId = useTenantId()
  const api = useApi()
  const projects = useQuery({
    queryKey: ['tenant', tenantId, 'migration-projects'],
    queryFn: () => api.get<MigrationProject[]>(tenantApi(tenantId, '/migration-projects')),
  })
  return (
    <QueryState query={projects}>
      {(found) =>
        found.length === 0 ? (
          <EmptyState>No migration projects yet. Create one, then import the bots you exported from the Control Room.</EmptyState>
        ) : (
          <Table striped highlightOnHover>
            <Table.Thead>
              <Table.Tr>
                <Table.Th>Name</Table.Th>
                <Table.Th>Status</Table.Th>
                <Table.Th>Bots</Table.Th>
                <Table.Th>Accepted</Table.Th>
                <Table.Th>Live</Table.Th>
                <Table.Th>Changed</Table.Th>
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {found.map((p) => (
                <Table.Tr key={p.id}>
                  <Table.Td>
                    <Anchor component={Link} to={`/t/${tenantId}/migration/${p.id}`} size="sm">
                      {p.name}
                    </Anchor>
                  </Table.Td>
                  <Table.Td>
                    <StatusBadge value={p.status} />
                  </Table.Td>
                  <Table.Td>{p.bots}</Table.Td>
                  <Table.Td>{(p.byStatus.ACCEPTED ?? 0) + (p.byStatus.LIVE ?? 0)}</Table.Td>
                  <Table.Td>{p.byStatus.LIVE ?? 0}</Table.Td>
                  <Table.Td>{formatDateTime(p.updatedAt)}</Table.Td>
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
        )
      }
    </QueryState>
  )
}

const KINDS: Record<string, string> = { condition: 'Condition', iterator: 'Loop over', trigger: 'Trigger' }

/** "condition:File.fileExists" and "Python.*" in words. */
function featureName(feature: string) {
  const [kind, rest] = feature.includes(':') ? [feature.slice(0, feature.indexOf(':')), feature.slice(feature.indexOf(':') + 1)] : ['', feature]
  const name = rest === '*' ? 'everything else' : rest.endsWith('.*') ? `${rest.slice(0, -2)}: everything else` : rest
  return KINDS[kind] ? `${KINDS[kind]}: ${name}` : name
}

function CompatibilityTable() {
  const tenantId = useTenantId()
  const api = useApi()
  const [search, setSearch] = useState('')
  const [level, setLevel] = useState<string | null>(null)
  const entries = useQuery({
    queryKey: ['tenant', tenantId, 'migration-compatibility'],
    queryFn: () => api.get<CompatibilityEntry[]>(tenantApi(tenantId, '/migration-compatibility')),
    staleTime: Infinity,
  })
  const wanted = search.trim().toLowerCase()
  return (
    <Stack>
      <Text size="sm">
        What the platform knows about the actions of Automation Anywhere. Actions of packages that are not listed need a manual review.
      </Text>
      <Group>
        <TextInput placeholder="Search" aria-label="Search" value={search} onChange={(e) => setSearch(e.currentTarget.value)} />
        <Select placeholder="Any class" aria-label="Class" clearable data={(Object.keys(COMPATIBILITY) as Compatibility[]).map((k) => ({ value: k, label: COMPATIBILITY[k].label }))} value={level} onChange={setLevel} />
      </Group>
      <QueryState query={entries}>
        {(all) => {
          const found = all.filter((e) => (!level || e.compatibility === level) && (!wanted || `${e.feature} ${e.target} ${e.reason}`.toLowerCase().includes(wanted)))
          return (
            <Table striped>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Feature</Table.Th>
                  <Table.Th>Class</Table.Th>
                  <Table.Th>Used here instead</Table.Th>
                  <Table.Th>Reason</Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {found.map((e) => (
                  <Table.Tr key={e.feature}>
                    <Table.Td>{featureName(e.feature)}</Table.Td>
                    <Table.Td>
                      <CompatibilityBadge value={e.compatibility} />
                    </Table.Td>
                    <Table.Td>{e.target || '—'}</Table.Td>
                    <Table.Td>
                      <Text size="sm">{e.reason}</Text>
                    </Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          )
        }}
      </QueryState>
    </Stack>
  )
}

export function MigrationPage() {
  const tenantId = useTenantId()
  const { permissions } = useAccess(tenantId)
  const [adding, setAdding] = useState(false)
  return (
    <>
      <PageHeader
        title="Migration"
        description="Moves bots from Automation Anywhere to this platform and shows whether they still do the same."
        actions={permissions.canAnywhere('migration:manage') && <Button onClick={() => setAdding(true)}>New project</Button>}
      />
      <Alert variant="light" mb="md">
        A bot is rebuilt as a workflow as far as rules allow. What they cannot rebuild becomes an open point for a person. A migrated automation runs in production only after its tests have passed and somebody has accepted it.
      </Alert>
      <Tabs defaultValue="projects" keepMounted={false}>
        <Tabs.List mb="md">
          <Tabs.Tab value="projects">Projects</Tabs.Tab>
          <Tabs.Tab value="compatibility">Compatibility</Tabs.Tab>
        </Tabs.List>
        <Tabs.Panel value="projects">
          <Projects />
        </Tabs.Panel>
        <Tabs.Panel value="compatibility">
          <CompatibilityTable />
        </Tabs.Panel>
      </Tabs>
      <NewProject opened={adding} onClose={() => setAdding(false)} />
    </>
  )
}
