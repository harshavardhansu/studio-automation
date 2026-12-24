import { Alert, Badge, Button, Card, Code, Group, List, Modal, Select, SimpleGrid, Stack, Table, Tabs, Text, Textarea, TextInput } from '@mantine/core'
import { notifications } from '@mantine/notifications'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useRef, useState } from 'react'
import { useSearchParams } from 'react-router'
import { ApiError, errorMessage, useApi } from '../api/client'
import { tenantApi, useAccess, useTenantId } from '../api/hooks'
import type { Installation, PackageDetail, PackageSummary, Publisher } from '../api/packages'
import type { Automation, Connector, Page } from '../api/types'
import { EmptyState, PageHeader, QueryState } from '../components/common'
import { formatDateTime, useActionMutation } from '../components/helpers'
import { InstalledItems, PackageModal, PublishedBy, UpdateModal } from '../components/packages'

const FINGERPRINT = /^[0-9a-f]{4}(-[0-9a-f]{4}){7}$/

function usePackages(tenantId: string) {
  const api = useApi()
  return useQuery({
    queryKey: ['tenant', tenantId, 'packages', 'list'],
    queryFn: () => api.get<PackageSummary[]>(tenantApi(tenantId, '/packages')),
  })
}

/** Uploads a package. For an unknown publisher it first asks whether to trust the key. */
function Upload({ onDone }: { onDone: (packageId: string, version: string) => void }) {
  const tenantId = useTenantId()
  const api = useApi()
  const client = useQueryClient()
  const input = useRef<HTMLInputElement>(null)
  const [file, setFile] = useState<File | null>(null)
  const [unknown, setUnknown] = useState<{ publisher: string; fingerprint: string } | null>(null)
  const [busy, setBusy] = useState(false)
  const send = async (content: File, trust: { publisher: string; fingerprint: string } | null) => {
    setBusy(true)
    try {
      if (trust) await api.post(tenantApi(tenantId, '/trusted-publishers'), { name: trust.publisher, fingerprint: trust.fingerprint })
      const detail = await api.upload<PackageDetail>(tenantApi(tenantId, '/packages'), content)
      await client.invalidateQueries({ queryKey: ['tenant', tenantId, 'packages'] })
      setUnknown(null)
      onDone(detail.package.packageId, detail.package.version)
    } catch (error) {
      if (error instanceof ApiError && error.type.endsWith(':publisher-not-trusted')) {
        setUnknown({ publisher: String(error.problem.publisher), fingerprint: String(error.problem.fingerprint) })
      } else {
        notifications.show({ color: 'red', title: 'The package was not accepted', message: errorMessage(error), autoClose: 8000 })
      }
    } finally {
      setBusy(false)
    }
  }
  return (
    <>
      <input
        ref={input}
        type="file"
        accept=".studiopkg"
        hidden
        aria-label="Package file"
        onChange={(e) => {
          const picked = e.currentTarget.files?.[0]
          e.currentTarget.value = ''
          if (!picked) return
          setFile(picked)
          void send(picked, null)
        }}
      />
      <Button loading={busy} onClick={() => input.current?.click()}>
        Upload a package
      </Button>
      <Modal opened={!!unknown} onClose={() => setUnknown(null)} title="Do you trust this publisher?">
        {unknown && (
          <Stack>
            <Text size="sm">
              The package says it comes from <b>{unknown.publisher}</b>. Anybody can write a name into a package. What proves the origin is this key:
            </Text>
            <Code block>{unknown.fingerprint}</Code>
            <Text size="sm">Compare it with the key the publisher gave you in another way, for example on the phone. From then on, all packages with this key can be uploaded.</Text>
            <Group justify="flex-end">
              <Button variant="default" onClick={() => setUnknown(null)}>
                Do not trust
              </Button>
              <Button color="orange" loading={busy} onClick={() => file && void send(file, unknown)}>
                Trust this key and upload
              </Button>
            </Group>
          </Stack>
        )}
      </Modal>
    </>
  )
}

const EMPTY = { automationId: null as string | null, packageId: '', version: '1.0.0', name: '', summary: '', publisher: '', license: 'Internal use only', readme: '' }

function CreatePackage({ onClose }: { onClose: () => void }) {
  const tenantId = useTenantId()
  const api = useApi()
  const [form, setForm] = useState(EMPTY)
  const set = (changes: Partial<typeof EMPTY>) => setForm({ ...form, ...changes })
  const automations = useQuery({
    queryKey: ['tenant', tenantId, 'automations', 'for-packages'],
    queryFn: () => api.get<Page<Automation>>(tenantApi(tenantId, '/automations?size=200')),
  })
  const create = useActionMutation({
    action: () => api.download(tenantApi(tenantId, '/packages/create'), 'package.studiopkg', form),
    invalidate: [['tenant', tenantId, 'packages']],
    successMessage: 'The package was created and signed.',
    onSuccess: onClose,
  })
  const complete = form.automationId && /^[a-z0-9][a-z0-9-]*\/[a-z0-9][a-z0-9-]*$/.test(form.packageId) && /^\d+\.\d+\.\d+$/.test(form.version) && form.name.trim() && form.summary.trim() && form.publisher.trim() && form.license.trim()
  return (
    <Modal opened onClose={onClose} title="Create a package" size="lg">
      <Stack>
        <Text size="sm">The newest published version of the automation and of every workflow it runs goes into one signed file. Connections, credentials, values of settings and roles stay here.</Text>
        <Select label="Automation" required searchable data={(automations.data?.items ?? []).map((a) => ({ value: a.id, label: a.name }))} value={form.automationId} onChange={(v) => set({ automationId: v, name: form.name || (automations.data?.items.find((a) => a.id === v)?.name ?? '') })} />
        <Group grow align="flex-start">
          <TextInput label="Id" required description="publisher/name, in lowercase letters, digits and '-'" value={form.packageId} onChange={(e) => set({ packageId: e.currentTarget.value })} />
          <TextInput label="Version" required description="For example 1.2.0. A version never changes." value={form.version} onChange={(e) => set({ version: e.currentTarget.value })} />
        </Group>
        <TextInput label="Name" required maxLength={100} value={form.name} onChange={(e) => set({ name: e.currentTarget.value })} />
        <TextInput label="What it does, in one sentence" required maxLength={500} value={form.summary} onChange={(e) => set({ summary: e.currentTarget.value })} />
        <Group grow align="flex-start">
          <TextInput label="Publisher" required maxLength={100} value={form.publisher} onChange={(e) => set({ publisher: e.currentTarget.value })} />
          <TextInput label="Licence" required maxLength={100} value={form.license} onChange={(e) => set({ license: e.currentTarget.value })} />
        </Group>
        <Textarea label="Guide" description="What to do after the installation. Headings with #, lists with 1. or -" autosize minRows={4} maxRows={14} value={form.readme} onChange={(e) => set({ readme: e.currentTarget.value })} />
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button disabled={!complete} loading={create.isPending} onClick={() => create.mutate(undefined)}>
            Create and download
          </Button>
        </Group>
      </Stack>
    </Modal>
  )
}

function Packages({ onOpen }: { onOpen: (packageId: string, version: string) => void }) {
  const packages = usePackages(useTenantId())
  return (
    <QueryState query={packages}>
      {(items) => (
        <SimpleGrid cols={{ base: 1, sm: 2, lg: 3 }}>
          {items.map((p) => (
            <Card key={p.packageId} withBorder component="article" aria-label={p.name}>
              <Stack gap="xs" justify="space-between" h="100%">
                <Stack gap="xs">
                  <Group justify="space-between" wrap="nowrap" align="flex-start">
                    <Text fw={600}>{p.name}</Text>
                    <Badge variant="outline" color="gray" style={{ flexShrink: 0 }}>
                      {p.version}
                    </Badge>
                  </Group>
                  <Text size="sm">{p.summary}</Text>
                </Stack>
                <Group justify="space-between">
                  <Stack gap={2}>
                    <PublishedBy publisher={p.publisher} fingerprint={p.fingerprint} />
                    {p.installations > 0 && (
                      <Text size="xs" c="dimmed">
                        Installed {p.installations === 1 ? 'once' : `${p.installations} times`}
                      </Text>
                    )}
                  </Stack>
                  <Button size="xs" variant="light" onClick={() => onOpen(p.packageId, p.version)}>
                    Details
                  </Button>
                </Group>
              </Stack>
            </Card>
          ))}
        </SimpleGrid>
      )}
    </QueryState>
  )
}

function Installed({ canManage }: { canManage: boolean }) {
  const tenantId = useTenantId()
  const api = useApi()
  const [updating, setUpdating] = useState<Installation | null>(null)
  const packages = usePackages(tenantId)
  const installations = useQuery({
    queryKey: ['tenant', tenantId, 'packages', 'installations'],
    queryFn: () => api.get<Installation[]>(tenantApi(tenantId, '/package-installations')),
  })
  return (
    <QueryState query={installations}>
      {(items) =>
        items.length === 0 ? (
          <EmptyState>Nothing has been installed yet.</EmptyState>
        ) : (
          <Stack>
            {items.map((i) => (
              <Card key={i.id} withBorder>
                <Group justify="space-between" align="flex-start">
                  <Stack gap={2}>
                    <Group gap="xs">
                      <Text fw={600}>{[i.prefix, i.name].filter(Boolean).join(' ')}</Text>
                      <Badge variant="outline" color="gray">
                        {i.version}
                      </Badge>
                      {i.newest !== i.version && (
                        <Badge variant="light" color="blue">
                          {i.newest} is available
                        </Badge>
                      )}
                    </Group>
                    <Text size="xs" c="dimmed">
                      Installed by {i.installedBy}, {formatDateTime(i.installedAt)}
                    </Text>
                  </Stack>
                  {canManage && (
                    <Button size="xs" variant="light" onClick={() => setUpdating(i)}>
                      Update
                    </Button>
                  )}
                </Group>
                <InstalledItems tenantId={tenantId} installation={i} />
              </Card>
            ))}
            {updating && (
              <UpdateModal
                tenantId={tenantId}
                installation={updating}
                versions={packages.data?.find((p) => p.packageId === updating.packageId)?.versions ?? [updating.version]}
                onClose={() => setUpdating(null)}
              />
            )}
          </Stack>
        )
      }
    </QueryState>
  )
}

function Connectors() {
  const tenantId = useTenantId()
  const api = useApi()
  const connectors = useQuery({
    queryKey: ['tenant', tenantId, 'connectors'],
    queryFn: () => api.get<Connector[]>(tenantApi(tenantId, '/connectors')),
    staleTime: Infinity,
  })
  return (
    <Stack>
      <Text size="sm">What workflows can use through a connection. A connector from others is installed by the operator of the platform and by the owner of each worker, because its code runs on the worker.</Text>
      <QueryState query={connectors}>
        {(items) => (
          <SimpleGrid cols={{ base: 1, md: 2 }}>
            {items.map((c) => (
              <Card key={c.key} withBorder component="article" aria-label={c.name}>
                <Stack gap="xs">
                  <Group justify="space-between" wrap="nowrap" align="flex-start">
                    <Text fw={600}>{c.name}</Text>
                    <Badge variant="outline" color="gray" style={{ flexShrink: 0 }}>
                      {c.version}
                    </Badge>
                  </Group>
                  <Text size="sm">{c.description}</Text>
                  <PublishedBy publisher={c.extension ? `${c.extension.publisher} (${c.extension.package} ${c.extension.version})` : ''} fingerprint={c.extension?.fingerprint ?? null} />
                  <List size="sm">
                    {c.operations
                      .filter((o) => !o.internal)
                      .map((o) => (
                        <List.Item key={o.name}>
                          {o.label}
                          {o.changes && (
                            <Text span size="xs" c="dimmed">
                              {' '}
                              (can change something)
                            </Text>
                          )}
                        </List.Item>
                      ))}
                  </List>
                </Stack>
              </Card>
            ))}
          </SimpleGrid>
        )}
      </QueryState>
    </Stack>
  )
}

function Publishers({ canManage }: { canManage: boolean }) {
  const tenantId = useTenantId()
  const api = useApi()
  const key = ['tenant', tenantId, 'publishers']
  const [name, setName] = useState('')
  const [fingerprint, setFingerprint] = useState('')
  const publishers = useQuery({ queryKey: key, queryFn: () => api.get<Publisher[]>(tenantApi(tenantId, '/trusted-publishers')) })
  const own = useQuery({
    queryKey: ['tenant', tenantId, 'packages', 'own-key'],
    queryFn: () => api.get<{ fingerprint: string | null }>(tenantApi(tenantId, '/packages/own-key')),
  })
  const add = useActionMutation({
    action: () => api.post<Publisher[]>(tenantApi(tenantId, '/trusted-publishers'), { name, fingerprint: fingerprint.trim() }),
    invalidate: [key],
    successMessage: `Packages of ${name} can be uploaded now`,
    onSuccess: () => {
      setName('')
      setFingerprint('')
    },
  })
  const remove = useActionMutation({
    action: (p: Publisher) => api.del(tenantApi(tenantId, `/trusted-publishers/${p.id}`)),
    invalidate: [key, ['tenant', tenantId, 'packages']],
    successMessage: 'Not trusted any more. What was installed keeps running.',
  })
  return (
    <Stack>
      <Alert color="gray" title="The key of this tenant">
        {own.data?.fingerprint ? (
          <>
            Others need it to install packages you create: <Code>{own.data.fingerprint}</Code>
          </>
        ) : (
          'It is made when somebody creates the first package.'
        )}
      </Alert>
      <QueryState query={publishers}>
        {(items) =>
          items.length === 0 ? (
            <EmptyState>No publisher is trusted yet. Only the templates of the platform and your own packages can be installed.</EmptyState>
          ) : (
            <Table>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Publisher</Table.Th>
                  <Table.Th>Key</Table.Th>
                  <Table.Th>Trusted by</Table.Th>
                  <Table.Th />
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {items.map((p) => (
                  <Table.Tr key={p.id}>
                    <Table.Td>{p.name}</Table.Td>
                    <Table.Td>
                      <Code>{p.fingerprint}</Code>
                    </Table.Td>
                    <Table.Td>
                      <Text size="sm">{p.addedBy}</Text>
                      <Text size="xs" c="dimmed">
                        {formatDateTime(p.addedAt)}
                      </Text>
                    </Table.Td>
                    <Table.Td>
                      {canManage && (
                        <Button
                          size="xs"
                          variant="subtle"
                          color="red"
                          onClick={() => {
                            if (window.confirm(`Stop trusting ${p.name}? Its packages can then not be installed or used for an update any more.`)) remove.mutate(p)
                          }}
                        >
                          Stop trusting
                        </Button>
                      )}
                    </Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          )
        }
      </QueryState>
      {canManage && (
        <Group align="flex-end">
          <TextInput label="Publisher" value={name} maxLength={100} onChange={(e) => setName(e.currentTarget.value)} />
          <TextInput label="Key" placeholder="0123-4567-…" w={360} value={fingerprint} onChange={(e) => setFingerprint(e.currentTarget.value)} spellCheck={false} />
          <Button disabled={!name.trim() || !FINGERPRINT.test(fingerprint.trim())} loading={add.isPending} onClick={() => add.mutate(undefined)}>
            Trust
          </Button>
        </Group>
      )}
    </Stack>
  )
}

export function MarketplacePage() {
  const tenantId = useTenantId()
  const { permissions } = useAccess(tenantId)
  const canManage = permissions.can('package:manage')
  const [params, setParams] = useSearchParams()
  const [open, setOpen] = useState<{ packageId: string; version: string } | null>(null)
  const [creating, setCreating] = useState(false)
  return (
    <>
      <PageHeader
        title="Marketplace"
        description="Templates for workflows, signed packages from others, and the connectors of this platform."
        actions={
          <>
            {permissions.can('package:publish') && (
              <Button variant="default" onClick={() => setCreating(true)}>
                Create a package
              </Button>
            )}
            {canManage && <Upload onDone={(packageId, version) => setOpen({ packageId, version })} />}
          </>
        }
      />
      <Tabs value={params.get('tab') ?? 'packages'} onChange={(tab) => setParams({ tab: tab ?? 'packages' }, { replace: true })} keepMounted={false}>
        <Tabs.List mb="md">
          <Tabs.Tab value="packages">Templates and packages</Tabs.Tab>
          <Tabs.Tab value="installed">Installed</Tabs.Tab>
          <Tabs.Tab value="connectors">Connectors</Tabs.Tab>
          <Tabs.Tab value="publishers">Publishers and keys</Tabs.Tab>
        </Tabs.List>
        <Tabs.Panel value="packages">
          <Packages onOpen={(packageId, version) => setOpen({ packageId, version })} />
        </Tabs.Panel>
        <Tabs.Panel value="installed">
          <Installed canManage={canManage} />
        </Tabs.Panel>
        <Tabs.Panel value="connectors">
          <Connectors />
        </Tabs.Panel>
        <Tabs.Panel value="publishers">
          <Publishers canManage={canManage} />
        </Tabs.Panel>
      </Tabs>
      {open && <PackageModal key={`${open.packageId} ${open.version}`} tenantId={tenantId} {...open} onClose={() => setOpen(null)} />}
      {creating && <CreatePackage onClose={() => setCreating(false)} />}
    </>
  )
}
