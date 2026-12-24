import { Alert, Anchor, Autocomplete, Badge, Button, Group, List, Modal, Radio, Select, Stack, Switch, Table, Text, TextInput } from '@mantine/core'
import { notifications } from '@mantine/notifications'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { Link } from 'react-router'
import { ApiError, errorMessage, useApi } from '../api/client'
import { tenantApi, useAccess } from '../api/hooks'
import { chosenNames, NAMED, NEEDS, packagePath, type Installation, type Need, type PackageDetail } from '../api/packages'
import type { Connection, Credential, Project, Workspace } from '../api/types'
import { QueryState } from './common'
import { useActionMutation } from './helpers'
import { SimpleText } from './SimpleText'

/** Who made a package. The name is only a claim; the key is what counts. */
export function PublishedBy({ publisher, fingerprint }: { publisher: string; fingerprint: string | null }) {
  return fingerprint === null ? (
    <Badge variant="light" color="blue">
      Part of the platform
    </Badge>
  ) : (
    <Text size="xs" c="dimmed">
      {publisher}, key {fingerprint}
    </Text>
  )
}

function InstallForm({ tenantId, detail, onDone }: { tenantId: string; detail: PackageDetail; onDone: (done: Installation) => void }) {
  const api = useApi()
  const { permissions } = useAccess(tenantId)
  const [workspaceId, setWorkspaceId] = useState<string | null>(null)
  const [projectId, setProjectId] = useState<string | null>(null)
  const [prefix, setPrefix] = useState('')
  const [chosen, setChosen] = useState<Record<string, string>>({})
  const [publish, setPublish] = useState(false)
  const workspaces = useQuery({
    queryKey: ['tenant', tenantId, 'workspaces'],
    queryFn: () => api.get<Workspace[]>(tenantApi(tenantId, '/workspaces')),
  })
  const projects = useQuery({
    queryKey: ['tenant', tenantId, 'workspaces', workspaceId, 'projects'],
    queryFn: () => api.get<Project[]>(tenantApi(tenantId, `/workspaces/${workspaceId}/projects`)),
    enabled: !!workspaceId,
  })
  const connections = useQuery({
    queryKey: ['tenant', tenantId, 'connections'],
    queryFn: () => api.get<Connection[]>(tenantApi(tenantId, '/connections')),
    enabled: permissions.can('connection:read'),
  })
  const credentials = useQuery({
    queryKey: ['tenant', tenantId, 'credentials'],
    queryFn: () => api.get<Credential[]>(tenantApi(tenantId, '/credentials')),
    enabled: permissions.can('credential:read'),
  })
  const known = (need: Need): string[] => [
    ...new Set(
      need.kind === 'CONNECTION'
        ? (connections.data ?? []).filter((c) => c.connector === need.detail).map((c) => c.name)
        : need.kind === 'CREDENTIAL'
          ? (credentials.data ?? []).map((c) => c.name)
          : [],
    ),
  ]
  const install = useActionMutation({
    action: () =>
      api.post<Installation>(tenantApi(tenantId, `${packagePath(detail.package.packageId, detail.package.version)}/installations`), {
        projectId,
        prefix: prefix.trim(),
        names: chosenNames(detail.needs, chosen),
        publish,
      }),
    invalidate: [['tenant', tenantId, 'packages'], ['tenant', tenantId, 'automations']],
    onSuccess: onDone,
  })
  const named = detail.needs.filter((n) => NAMED[n.kind])
  return (
    <Stack>
      <Group grow align="flex-start">
        <Select
          label="Workspace"
          required
          data={(workspaces.data ?? []).filter((w) => w.status === 'ACTIVE').map((w) => ({ value: w.id, label: w.name }))}
          value={workspaceId}
          onChange={(v) => {
            setWorkspaceId(v)
            setProjectId(null)
          }}
        />
        <Select
          label="Project"
          required
          disabled={!workspaceId}
          data={(projects.data ?? []).filter((p) => p.status === 'ACTIVE').map((p) => ({ value: p.id, label: p.name }))}
          value={projectId}
          onChange={setProjectId}
        />
      </Group>
      <TextInput label="Text before the names" description="For example the department, if you install the package more than once." value={prefix} maxLength={60} onChange={(e) => setPrefix(e.currentTarget.value)} />
      {named.map((n) => {
        const id = `${n.kind}:${n.name}`
        return (
          <Autocomplete
            key={id}
            label={`${NEEDS[n.kind]} '${n.name}'${n.kind === 'CONNECTION' ? ` (${n.detail})` : ''}`}
            description="How it is called here"
            data={known(n)}
            value={chosen[id] ?? n.name}
            onChange={(v) => setChosen({ ...chosen, [id]: v })}
          />
        )
      })}
      <Switch label="Publish every workflow that is complete" checked={publish} onChange={(e) => setPublish(e.currentTarget.checked)} />
      <Group justify="flex-end">
        <Button disabled={!projectId} loading={install.isPending} onClick={() => install.mutate(undefined)}>
          Install
        </Button>
      </Group>
    </Stack>
  )
}

/** Everything somebody should know before installing, then the form, then what is left to do. */
export function PackageModal({ tenantId, packageId, version, onClose }: { tenantId: string; packageId: string; version: string; onClose: () => void }) {
  const api = useApi()
  const { permissions } = useAccess(tenantId)
  const canManage = permissions.can('package:manage')
  const [shown, setShown] = useState(version)
  const [installing, setInstalling] = useState(false)
  const [done, setDone] = useState<Installation | null>(null)
  const detail = useQuery({
    queryKey: ['tenant', tenantId, 'packages', packageId, shown],
    queryFn: () => api.get<PackageDetail>(tenantApi(tenantId, packagePath(packageId, shown))),
  })
  const remove = useActionMutation({
    action: () => api.del(tenantApi(tenantId, packagePath(packageId, shown))),
    invalidate: [['tenant', tenantId, 'packages']],
    successMessage: 'Deleted. What was installed from it stays.',
    onSuccess: onClose,
  })
  return (
    <Modal opened onClose={onClose} size="xl" title={detail.data?.package.name ?? packageId}>
      <QueryState query={detail}>
        {(d) =>
          done ? (
            <Stack>
              <Text size="sm">Installed. Open each automation to finish it.</Text>
              <InstalledItems tenantId={tenantId} installation={done} />
            </Stack>
          ) : (
            <Stack>
              <Group justify="space-between" align="flex-start">
                <Stack gap={2}>
                  <PublishedBy publisher={d.package.publisher} fingerprint={d.package.fingerprint} />
                  <Text size="xs" c="dimmed">
                    {packageId}, licence: {d.package.license}
                  </Text>
                </Stack>
                <Select aria-label="Version" w={120} data={d.package.versions} value={shown} allowDeselect={false} onChange={(v) => v && setShown(v)} />
              </Group>
              {d.problems.length > 0 && (
                <Alert color="red" title="It cannot be installed here">
                  {d.problems.join(' ')}
                </Alert>
              )}
              {installing ? (
                <InstallForm tenantId={tenantId} detail={d} onDone={setDone} />
              ) : (
                <>
                  <SimpleText text={d.readme || d.package.summary} />
                  <Text fw={600} size="sm">
                    What it can do
                  </Text>
                  {d.effects.length === 0 ? (
                    <Text size="sm">Nothing outside the platform.</Text>
                  ) : (
                    <List size="sm">
                      {d.effects.map((e) => (
                        <List.Item key={e}>{e}</List.Item>
                      ))}
                    </List>
                  )}
                  {d.needs.length > 0 && (
                    <>
                      <Text fw={600} size="sm">
                        What it needs
                      </Text>
                      <List size="sm">
                        {d.needs.map((n) => (
                          <List.Item key={`${n.kind}:${n.name}`}>
                            {NEEDS[n.kind]}: {n.name}
                            {n.detail && ` (${n.detail})`}
                          </List.Item>
                        ))}
                      </List>
                    </>
                  )}
                  <Text fw={600} size="sm">
                    Workflows
                  </Text>
                  <List size="sm">
                    {d.workflows.map((w) => (
                      <List.Item key={w.key}>
                        {w.name}
                        {w.calls.length > 0 && `, runs ${w.calls.join(', ')}`}
                      </List.Item>
                    ))}
                  </List>
                  {canManage && (
                    <Group justify="flex-end">
                      {d.package.fingerprint !== null && (
                        <Button
                          variant="subtle"
                          color="red"
                          loading={remove.isPending}
                          onClick={() => {
                            if (window.confirm(`Delete version ${shown} of ${d.package.name} from the list?`)) remove.mutate(undefined)
                          }}
                        >
                          Delete this version
                        </Button>
                      )}
                      <Button disabled={d.problems.length > 0} onClick={() => setInstalling(true)}>
                        Install
                      </Button>
                    </Group>
                  )}
                </>
              )}
            </Stack>
          )
        }
      </QueryState>
    </Modal>
  )
}

export function InstalledItems({ tenantId, installation }: { tenantId: string; installation: Installation }) {
  return (
    <Table>
      <Table.Tbody>
        {installation.items.map((i) => (
          <Table.Tr key={i.key}>
            <Table.Td>
              <Anchor component={Link} to={`/t/${tenantId}/automations/${i.automationId}`} size="sm">
                {i.automationName}
              </Anchor>
              {i.changed && (
                <Text size="xs" c="dimmed">
                  Changed since the installation
                </Text>
              )}
            </Table.Td>
            <Table.Td>
              {i.errors.length === 0 ? (
                <Text size="sm">{i.publishedVersion ? `Published as v${i.publishedVersion}` : 'Complete, not published yet'}</Text>
              ) : (
                <>
                  <Text size="sm">{i.publishedVersion ? `v${i.publishedVersion} is published. In the draft:` : 'Still to do:'}</Text>
                  <List size="xs">
                    {i.errors.map((e) => (
                      <List.Item key={e}>{e}</List.Item>
                    ))}
                  </List>
                </>
              )}
            </Table.Td>
          </Table.Tr>
        ))}
      </Table.Tbody>
    </Table>
  )
}

/** Puts another version into the drafts. Somebody's changes are never overwritten without a question. */
export function UpdateModal({ tenantId, installation, versions, onClose }: { tenantId: string; installation: Installation; versions: string[]; onClose: () => void }) {
  const api = useApi()
  const client = useQueryClient()
  const [version, setVersion] = useState(installation.newest)
  const [publish, setPublish] = useState(false)
  const [changed, setChanged] = useState<string[]>([])
  const [decision, setDecision] = useState<'keep' | 'replace'>('keep')
  const [busy, setBusy] = useState(false)
  const send = async () => {
    setBusy(true)
    try {
      await api.post(tenantApi(tenantId, `/package-installations/${installation.id}/update`), { version, publish, changed: changed.length > 0 ? decision : 'refuse' })
      await client.invalidateQueries({ queryKey: ['tenant', tenantId, 'packages'] })
      notifications.show({ color: 'green', message: `The drafts now come from version ${version}.` })
      onClose()
    } catch (error) {
      const names = error instanceof ApiError ? error.problem.changed : undefined
      if (Array.isArray(names)) setChanged(names.map(String))
      else notifications.show({ color: 'red', title: 'Action failed', message: errorMessage(error), autoClose: 8000 })
    } finally {
      setBusy(false)
    }
  }
  return (
    <Modal opened onClose={onClose} title={`Update ${installation.name}`}>
      <Stack>
        <Text size="sm">Installed: {installation.version}. The workflows of the other version go into the drafts. Published versions keep running until you publish the drafts.</Text>
        <Select label="Version" data={versions} value={version} allowDeselect={false} onChange={(v) => v && setVersion(v)} />
        <Switch label="Publish every workflow that is complete" checked={publish} onChange={(e) => setPublish(e.currentTarget.checked)} />
        {changed.length > 0 && (
          <Alert color="yellow" title={`Somebody changed ${changed.join(', ')}`}>
            <Radio.Group value={decision} onChange={(v) => setDecision(v as 'keep' | 'replace')}>
              <Stack gap="xs">
                <Radio value="keep" label="Leave these as they are" />
                <Radio value="replace" label="Replace them; the changes in the drafts are lost" />
              </Stack>
            </Radio.Group>
          </Alert>
        )}
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button loading={busy} onClick={() => void send()}>
            Update
          </Button>
        </Group>
      </Stack>
    </Modal>
  )
}
