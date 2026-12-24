import { ActionIcon, Alert, Anchor, Breadcrumbs, Button, Card, FileInput, Group, List, Modal, Select, Stack, Table, Tabs, Text, TextInput, Textarea } from '@mantine/core'
import { IconPencil, IconTrash } from '@tabler/icons-react'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { Link, useParams } from 'react-router'
import { useApi } from '../api/client'
import { tenantApi, useAccess, useTenantId } from '../api/hooks'
import type { Batch, FeatureUse, ImportResult, MigrationBot, MigrationEvent, MigrationProjectDetail } from '../api/migration'
import { EmptyState, PageHeader, QueryState, StatusBadge } from '../components/common'
import { formatDateTime, useActionMutation } from '../components/helpers'
import { CompatibilityBadge, LineBar, RiskBadge, TestState } from '../components/migration'

function ImportModal({ projectId, opened, onClose }: { projectId: string; opened: boolean; onClose: () => void }) {
  const tenantId = useTenantId()
  const api = useApi()
  const [file, setFile] = useState<File | null>(null)
  const [result, setResult] = useState<ImportResult | null>(null)
  const upload = useActionMutation({
    action: (chosen: File) => api.upload<ImportResult>(tenantApi(tenantId, `/migration-projects/${projectId}/exports?name=${encodeURIComponent(chosen.name)}`), chosen),
    invalidate: [['tenant', tenantId, 'migration-projects']],
    onSuccess: (r) => {
      setResult(r)
      setFile(null)
    },
  })
  const close = () => {
    setResult(null)
    onClose()
  }
  return (
    <Modal opened={opened} onClose={close} title="Import bots">
      <Stack>
        <Text size="sm">
          Export the bots in the Control Room of Automation 360 and choose the zip file here. If you can, leave the packages out of the export. The content of a single bot (JSON) works too.
        </Text>
        <Text size="sm" c="dimmed">
          The file itself is not kept. Passwords and keys that stand in a bot as plain text are removed and reported.
        </Text>
        <FileInput label="Export" accept=".zip,.json" value={file} onChange={setFile} placeholder="Choose a file" />
        {result && (
          <Alert color={result.problems.length ? 'yellow' : 'green'} title={`${result.added} added, ${result.changed} changed, ${result.unchanged} unchanged`}>
            {[...result.problems, ...result.otherFiles.map((f) => `${f.path}: only task bots are converted`)].map((p) => (
              <Text key={p} size="sm">
                {p}
              </Text>
            ))}
          </Alert>
        )}
        <Group justify="flex-end">
          <Button variant="default" onClick={close}>
            Close
          </Button>
          <Button disabled={!file} loading={upload.isPending} onClick={() => file && upload.mutate(file)}>
            Import
          </Button>
        </Group>
      </Stack>
    </Modal>
  )
}

function Bots({ detail, canManage }: { detail: MigrationProjectDetail; canManage: boolean }) {
  const tenantId = useTenantId()
  const api = useApi()
  const assign = useActionMutation({
    action: ({ bot, batchId }: { bot: MigrationBot; batchId: string | null }) => api.put<void>(tenantApi(tenantId, `/migration-bots/${bot.id}/batch`), { batchId }),
    invalidate: [['tenant', tenantId, 'migration-projects']],
  })
  if (detail.bots.length === 0) return <EmptyState>No bots yet. Import an export of the Control Room.</EmptyState>
  return (
    <Table.ScrollContainer minWidth={900}>
      <Table striped highlightOnHover>
        <Table.Thead>
          <Table.Tr>
            <Table.Th>Bot</Table.Th>
            <Table.Th>Status</Table.Th>
            <Table.Th>Risk</Table.Th>
            <Table.Th>Lines</Table.Th>
            <Table.Th>Agreed tests passed</Table.Th>
            {detail.batches.length > 0 && <Table.Th>Batch</Table.Th>}
          </Table.Tr>
        </Table.Thead>
        <Table.Tbody>
          {detail.bots.map((b) => (
            <Table.Tr key={b.id} opacity={b.status === 'EXCLUDED' ? 0.6 : 1}>
              <Table.Td>
                <Anchor component={Link} to={`/t/${tenantId}/migration/${detail.project.id}/bots/${b.id}`} size="sm">
                  {b.name}
                </Anchor>
                <Text size="xs" c="dimmed">
                  {b.path}
                </Text>
              </Table.Td>
              <Table.Td>
                <StatusBadge value={b.status} />
              </Table.Td>
              <Table.Td>
                <RiskBadge risk={b.risk} />
              </Table.Td>
              <Table.Td>
                <LineBar lines={b.lines} />
              </Table.Td>
              <Table.Td>
                <TestState tests={b.tests} />
              </Table.Td>
              {detail.batches.length > 0 && (
                <Table.Td>
                  <Select
                    size="xs"
                    aria-label={`Batch of ${b.name}`}
                    placeholder="None"
                    clearable
                    disabled={!canManage}
                    data={detail.batches.map((x) => ({ value: x.id, label: x.name }))}
                    value={b.batchId}
                    onChange={(batchId) => assign.mutate({ bot: b, batchId })}
                  />
                </Table.Td>
              )}
            </Table.Tr>
          ))}
        </Table.Tbody>
      </Table>
    </Table.ScrollContainer>
  )
}

function Features({ projectId }: { projectId: string }) {
  const tenantId = useTenantId()
  const api = useApi()
  const features = useQuery({
    queryKey: ['tenant', tenantId, 'migration-projects', projectId, 'features'],
    queryFn: () => api.get<FeatureUse[]>(tenantApi(tenantId, `/migration-projects/${projectId}/features`)),
  })
  return (
    <QueryState query={features}>
      {(found) =>
        found.length === 0 ? (
          <EmptyState>Nothing to show before bots are imported.</EmptyState>
        ) : (
          <Table striped>
            <Table.Thead>
              <Table.Tr>
                <Table.Th>Action</Table.Th>
                <Table.Th>Class</Table.Th>
                <Table.Th>Uses</Table.Th>
                <Table.Th>To build</Table.Th>
                <Table.Th>Bots</Table.Th>
                <Table.Th>Used here instead</Table.Th>
                <Table.Th>Reason</Table.Th>
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {found.map((f) => (
                <Table.Tr key={f.feature}>
                  <Table.Td>{f.title}</Table.Td>
                  <Table.Td>
                    <CompatibilityBadge value={f.compatibility} />
                  </Table.Td>
                  <Table.Td>{f.lines.converted + f.lines.check + f.lines.open + f.lines.leftOut}</Table.Td>
                  <Table.Td>{f.lines.open}</Table.Td>
                  <Table.Td>{f.bots}</Table.Td>
                  <Table.Td>{f.target || '—'}</Table.Td>
                  <Table.Td>
                    <Text size="sm">{f.reason}</Text>
                  </Table.Td>
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
        )
      }
    </QueryState>
  )
}

/** Which connection or credential stands for what the bots used. */
function Names({ detail, canManage }: { detail: MigrationProjectDetail; canManage: boolean }) {
  const tenantId = useTenantId()
  const api = useApi()
  const { project } = detail
  const [names, setNames] = useState<Record<string, string>>({})
  const [timeZone, setTimeZone] = useState(project.timeZone)
  const save = useActionMutation({
    action: () =>
      api.patch(tenantApi(tenantId, `/migration-projects/${project.id}`), {
        name: project.name,
        description: project.description,
        status: project.status,
        timeZone,
        mappings: { ...project.mappings, ...names },
        version: project.version,
      }),
    invalidate: [['tenant', tenantId, 'migration-projects']],
    successMessage: 'Saved. Convert the bots again to use the new names.',
    onSuccess: () => setNames({}),
  })
  const needs = detail.needs.filter((n) => n.kind !== 'BOT')
  const places = { CONNECTION: { label: 'Connections', to: 'connections' }, CREDENTIAL: { label: 'Credentials', to: 'credentials' } }
  return (
    <Stack>
      <Text size="sm">
        Bots carry servers and credential names inside them; workflows use connections and credentials by name. An export never contains the values of credentials, so enter them here once more.
      </Text>
      {needs.length === 0 ? (
        <EmptyState>The bots need no connection or credential.</EmptyState>
      ) : (
        <Table striped>
          <Table.Thead>
            <Table.Tr>
              <Table.Th>Used by the bots</Table.Th>
              <Table.Th>Purpose</Table.Th>
              <Table.Th>Name here</Table.Th>
              <Table.Th>Exists</Table.Th>
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {needs.map((n) => (
              <Table.Tr key={n.key}>
                <Table.Td>{n.key.replace(/^(credential|database|mail):/, '')}</Table.Td>
                <Table.Td>
                  <Text size="sm">{n.purpose}</Text>
                </Table.Td>
                <Table.Td>
                  <TextInput size="xs" aria-label={`Name for ${n.key}`} disabled={!canManage} value={names[n.key] ?? n.name} onChange={(e) => setNames({ ...names, [n.key]: e.currentTarget.value })} />
                </Table.Td>
                <Table.Td>
                  {n.exists ? (
                    'yes'
                  ) : (
                    <Text size="sm">
                      no, create it under{' '}
                      <Anchor component={Link} size="sm" to={`/t/${tenantId}/${places[n.kind as 'CONNECTION' | 'CREDENTIAL'].to}`}>
                        {places[n.kind as 'CONNECTION' | 'CREDENTIAL'].label}
                      </Anchor>
                    </Text>
                  )}
                </Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
      )}
      <Group align="flex-end">
        <TextInput label="Time zone of the bots' machines" disabled={!canManage} value={timeZone} onChange={(e) => setTimeZone(e.currentTarget.value)} />
        {canManage && (
          <Button disabled={Object.keys(names).length === 0 && timeZone === project.timeZone} loading={save.isPending} onClick={() => save.mutate(undefined)}>
            Save
          </Button>
        )}
      </Group>
    </Stack>
  )
}

const EMPTY_BATCH = { name: '', plannedFor: null as string | null, cutoverPlan: '', rollbackPlan: '' }

function Batches({ detail, canManage }: { detail: MigrationProjectDetail; canManage: boolean }) {
  const tenantId = useTenantId()
  const api = useApi()
  const base = tenantApi(tenantId, `/migration-projects/${detail.project.id}/batches`)
  const [form, setForm] = useState<(typeof EMPTY_BATCH & Partial<Batch>) | null>(null)
  const invalidate = [['tenant', tenantId, 'migration-projects']]
  const save = useActionMutation({
    action: (b: typeof EMPTY_BATCH & Partial<Batch>) => {
      const body = { name: b.name, plannedFor: b.plannedFor || null, cutoverPlan: b.cutoverPlan, rollbackPlan: b.rollbackPlan }
      return b.id ? api.patch<unknown>(`${base}/${b.id}`, { ...body, version: b.version }) : api.post<unknown>(base, body)
    },
    invalidate,
    onSuccess: () => setForm(null),
  })
  const remove = useActionMutation({ action: (b: Batch) => api.del(`${base}/${b.id}`), invalidate })
  return (
    <Stack>
      <Group justify="space-between">
        <Text size="sm">Bots that change over together, with a plan for the change and one for the way back.</Text>
        {canManage && (
          <Button size="xs" onClick={() => setForm(EMPTY_BATCH)}>
            Plan a batch
          </Button>
        )}
      </Group>
      {detail.batches.length === 0 && <EmptyState>No batches planned.</EmptyState>}
      {detail.batches.map((b) => (
        <Card key={b.id} withBorder>
          <Group justify="space-between" mb="xs">
            <Text fw={600}>
              {b.name}
              {b.plannedFor ? `, planned for ${b.plannedFor}` : ''}
            </Text>
            <Group gap="xs">
              <Text size="sm" c="dimmed">
                {b.live} of {b.bots} live
              </Text>
              {canManage && (
                <>
                  <ActionIcon variant="subtle" aria-label={`Change ${b.name}`} onClick={() => setForm(b)}>
                    <IconPencil size={16} />
                  </ActionIcon>
                  <ActionIcon variant="subtle" color="red" aria-label={`Delete ${b.name}`} loading={remove.isPending} onClick={() => remove.mutate(b)}>
                    <IconTrash size={16} />
                  </ActionIcon>
                </>
              )}
            </Group>
          </Group>
          <Group align="flex-start" grow>
            <Stack gap={2}>
              <Text size="xs" c="dimmed">
                Change over
              </Text>
              <Text size="sm" style={{ whiteSpace: 'pre-wrap' }}>
                {b.cutoverPlan || 'No plan yet.'}
              </Text>
            </Stack>
            <Stack gap={2}>
              <Text size="xs" c="dimmed">
                Way back
              </Text>
              <Text size="sm" style={{ whiteSpace: 'pre-wrap' }}>
                {b.rollbackPlan || 'No plan yet.'}
              </Text>
            </Stack>
          </Group>
        </Card>
      ))}
      <Modal opened={!!form} onClose={() => setForm(null)} title={form?.id ? 'Change the batch' : 'Plan a batch'} size="lg">
        {form && (
          <Stack>
            <TextInput label="Name" required value={form.name} onChange={(e) => setForm({ ...form, name: e.currentTarget.value })} />
            <TextInput label="Planned for" type="date" value={form.plannedFor ?? ''} onChange={(e) => setForm({ ...form, plannedFor: e.currentTarget.value })} />
            <Textarea label="Change over" description="Who stops the schedules in the Control Room, what is checked, who is told." autosize minRows={3} value={form.cutoverPlan} onChange={(e) => setForm({ ...form, cutoverPlan: e.currentTarget.value })} />
            <Textarea label="Way back" description="When you go back, who decides, and how the original is started again." autosize minRows={3} value={form.rollbackPlan} onChange={(e) => setForm({ ...form, rollbackPlan: e.currentTarget.value })} />
            <Group justify="flex-end">
              <Button variant="default" onClick={() => setForm(null)}>
                Cancel
              </Button>
              <Button disabled={!form.name.trim()} loading={save.isPending} onClick={() => save.mutate(form)}>
                Save
              </Button>
            </Group>
          </Stack>
        )}
      </Modal>
    </Stack>
  )
}

export function MigrationHistory({ projectId, botId }: { projectId: string; botId?: string }) {
  const tenantId = useTenantId()
  const api = useApi()
  const events = useQuery({
    queryKey: ['tenant', tenantId, 'migration-projects', projectId, 'history', botId],
    queryFn: () => api.get<MigrationEvent[]>(tenantApi(tenantId, `/migration-projects/${projectId}/history${botId ? `?botId=${botId}` : ''}`)),
  })
  return (
    <QueryState query={events}>
      {(found) => (
        <Table striped>
          <Table.Tbody>
            {found.map((e, i) => (
              <Table.Tr key={i}>
                <Table.Td>
                  <Text size="sm">{formatDateTime(e.createdAt)}</Text>
                </Table.Td>
                <Table.Td>
                  <Text size="sm">{e.message}</Text>
                </Table.Td>
                <Table.Td>
                  <Text size="sm" c="dimmed">
                    {e.actor}
                  </Text>
                </Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
      )}
    </QueryState>
  )
}

export function MigrationProjectPage() {
  const tenantId = useTenantId()
  const { migrationId = '' } = useParams()
  const api = useApi()
  const { permissions } = useAccess(tenantId)
  const [importing, setImporting] = useState(false)
  const detail = useQuery({
    queryKey: ['tenant', tenantId, 'migration-projects', migrationId],
    queryFn: () => api.get<MigrationProjectDetail>(tenantApi(tenantId, `/migration-projects/${migrationId}`)),
    refetchInterval: 15_000,
  })
  const convertAll = useActionMutation({
    action: async (bots: MigrationBot[]) => {
      for (const b of bots) await api.post(tenantApi(tenantId, `/migration-bots/${b.id}/conversion`), {})
      return bots.length
    },
    invalidate: [['tenant', tenantId, 'migration-projects'], ['tenant', tenantId, 'automations']],
    successMessage: (n) => `${n} bot(s) converted`,
  })
  const report = useActionMutation({
    action: () => api.download(tenantApi(tenantId, `/migration-projects/${migrationId}/report`), 'migration.md'),
    invalidate: [],
  })
  return (
    <QueryState query={detail}>
      {(d) => {
        const canManage = permissions.can('migration:manage', d.project.workspaceId)
        const waiting = d.bots.filter((b) => b.status === 'IMPORTED')
        const secrets = d.bots.filter((b) => b.risk.reasons.some((r) => r.startsWith('held secrets')))
        return (
          <>
            <Breadcrumbs mb="xs">
              <Anchor component={Link} to={`/t/${tenantId}/migration`} size="sm">
                Migration
              </Anchor>
            </Breadcrumbs>
            <PageHeader
              title={d.project.name}
              description={d.project.description || undefined}
              actions={
                <>
                  <Button variant="default" loading={report.isPending} onClick={() => report.mutate(undefined)}>
                    Report
                  </Button>
                  {canManage && waiting.length > 0 && (
                    <Button variant="default" loading={convertAll.isPending} onClick={() => convertAll.mutate(waiting)}>
                      Convert {waiting.length} bot(s)
                    </Button>
                  )}
                  {canManage && <Button onClick={() => setImporting(true)}>Import bots</Button>}
                </>
              }
            />
            {secrets.length > 0 && (
              <Alert color="red" mb="md" title="Bots held passwords or keys as plain text">
                <Text size="sm">They were removed here, but everybody who can open the bots in the Control Room can read them. Change them:</Text>
                <List size="sm">
                  {secrets.map((b) => (
                    <List.Item key={b.id}>
                      <Anchor component={Link} size="sm" to={`/t/${tenantId}/migration/${d.project.id}/bots/${b.id}`}>
                        {b.name}
                      </Anchor>
                    </List.Item>
                  ))}
                </List>
              </Alert>
            )}
            <Tabs defaultValue="bots" keepMounted={false}>
              <Tabs.List mb="md">
                <Tabs.Tab value="bots">Bots</Tabs.Tab>
                <Tabs.Tab value="features">Actions used</Tabs.Tab>
                <Tabs.Tab value="names">Connections and credentials</Tabs.Tab>
                <Tabs.Tab value="batches">Batches</Tabs.Tab>
                <Tabs.Tab value="history">History</Tabs.Tab>
              </Tabs.List>
              <Tabs.Panel value="bots">
                <Bots detail={d} canManage={canManage} />
              </Tabs.Panel>
              <Tabs.Panel value="features">
                <Features projectId={d.project.id} />
              </Tabs.Panel>
              <Tabs.Panel value="names">
                <Names key={d.project.version} detail={d} canManage={canManage} />
              </Tabs.Panel>
              <Tabs.Panel value="batches">
                <Batches detail={d} canManage={canManage} />
              </Tabs.Panel>
              <Tabs.Panel value="history">
                <MigrationHistory projectId={d.project.id} />
              </Tabs.Panel>
            </Tabs>
            <ImportModal projectId={d.project.id} opened={importing} onClose={() => setImporting(false)} />
          </>
        )
      }}
    </QueryState>
  )
}
