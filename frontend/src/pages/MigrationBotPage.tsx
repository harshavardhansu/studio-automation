import { Alert, Anchor, Breadcrumbs, Button, Card, Checkbox, Group, List, Modal, SegmentedControl, Stack, Table, Tabs, Text, TextInput, Textarea } from '@mantine/core'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { Link, useParams } from 'react-router'
import { useApi } from '../api/client'
import { tenantApi, useAccess, useTenantId } from '../api/hooks'
import type { LineResult, MigrationBotDetail, MigrationProjectDetail, ReportLine } from '../api/migration'
import { EmptyState, PageHeader, QueryState, Row, StatusBadge, WideTable } from '../components/common'
import { many, useActionMutation } from '../components/helpers'
import { LineBar, ResultBadge, RiskBadge } from '../components/migration'
import { MigrationHistory } from './MigrationProjectPage'
import { MigrationTests } from './MigrationTests'

function Lines({ detail }: { detail: MigrationBotDetail }) {
  const tenantId = useTenantId()
  const [filter, setFilter] = useState<'WORK' | 'ALL'>('WORK')
  const wanted: LineResult[] = ['OPEN', 'CHECK']
  const found = filter === 'ALL' ? detail.report : detail.report.filter((r) => wanted.includes(r.result))
  const studio = detail.bot.automationId && `/t/${tenantId}/automations/${detail.bot.automationId}/studio`
  const indent = (r: ReportLine) => (filter === 'ALL' ? Math.min(r.depth, 10) * 16 : 0)
  return (
    <Stack>
      <SegmentedControl style={{ alignSelf: 'flex-start' }} value={filter} onChange={(v) => setFilter(v as 'WORK' | 'ALL')} data={[{ value: 'WORK', label: 'What is left to do' }, { value: 'ALL', label: `All ${detail.report.length} lines` }]} />
      {found.length === 0 ? (
        <EmptyState>Every action was converted, and none needs a check.</EmptyState>
      ) : (
        <WideTable striped>
          <Table.Thead>
            <Table.Tr>
              <Table.Th>Line</Table.Th>
              <Table.Th>Action</Table.Th>
              <Table.Th>Result</Table.Th>
              <Table.Th>Note</Table.Th>
              <Table.Th>Activity</Table.Th>
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {found.map((r) => (
              <Table.Tr key={r.line}>
                <Table.Td>{r.line}</Table.Td>
                <Table.Td>
                  <Text size="sm" pl={indent(r)}>
                    {r.title}
                  </Text>
                </Table.Td>
                <Table.Td miw={130}>
                  <ResultBadge value={r.result} />
                </Table.Td>
                <Table.Td>
                  <Text size="sm" lineClamp={filter === 'ALL' ? 2 : undefined}>
                    {r.note}
                  </Text>
                </Table.Td>
                <Table.Td>
                  {r.nodeId && studio ? (
                    <Anchor component={Link} size="sm" to={`${studio}?activity=${r.nodeId}`}>
                      {r.nodeId}
                    </Anchor>
                  ) : (
                    '—'
                  )}
                </Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </WideTable>
      )}
    </Stack>
  )
}

function useProject(tenantId: string, projectId: string) {
  const api = useApi()
  return useQuery({
    queryKey: ['tenant', tenantId, 'migration-projects', projectId],
    queryFn: () => api.get<MigrationProjectDetail>(tenantApi(tenantId, `/migration-projects/${projectId}`)),
  })
}

function Facts({ detail, projectId }: { detail: MigrationBotDetail; projectId: string }) {
  const tenantId = useTenantId()
  const project = useProject(tenantId, projectId)
  const i = detail.inventory
  const lists: [string, string[]][] = [
    ['Inputs', Object.entries(detail.inputs).map(([k, t]) => `${k} (${t.toLowerCase()})`)],
    ['Outputs', Object.entries(detail.outputs).map(([k, t]) => `${k} (${t.toLowerCase()})`)],
    ['Triggers', i.triggers],
    ['Applications', i.applications],
    ['Servers', i.servers],
    ['Databases', i.databases],
    ['Files', i.files],
    ['Credentials', i.credentials.map((c) => `${c.locker ? `${c.locker} / ` : ''}${c.name} (${c.attributes.filter(Boolean).join(', ')})`)],
    ['Program code', i.code],
    ['Packages', i.packages.filter((p) => p.uses > 0).map((p) => `${p.name} ${p.version} (${p.uses})`)],
  ]
  return (
    <Stack>
      <Row>
        <Card withBorder>
          <Text size="xs" c="dimmed">
            Lines
          </Text>
          <Text>
            {i.lines}, of them {i.actions} actions{i.disabled ? `, ${i.disabled} disabled` : ''}
          </Text>
        </Card>
        <Card withBorder>
          <Text size="xs" c="dimmed">
            Error handling
          </Text>
          <Text>{i.tryBlocks ? `${many(i.tryBlocks, 'try block')}; ${many(i.unprotected, 'action')} outside` : 'none'}</Text>
        </Card>
        <Card withBorder>
          <Text size="xs" c="dimmed">
            SHA-256 of the original
          </Text>
          <Text size="xs" ff="monospace" style={{ wordBreak: 'break-all' }}>
            {detail.sha256}
          </Text>
        </Card>
      </Row>
      {i.calledBots.length > 0 && (
        <div>
          <Text size="sm" fw={600}>
            Called bots
          </Text>
          <List size="sm">
            {i.calledBots.map((path) => {
              const other = project.data?.bots.find((b) => b.path === path)
              return (
                <List.Item key={path}>
                  {other ? (
                    <>
                      <Anchor component={Link} size="sm" to={`/t/${tenantId}/migration/${projectId}/bots/${other.id}`}>
                        {path}
                      </Anchor>{' '}
                      ({other.versionNumber ? `published version ${other.versionNumber}` : 'not published yet'})
                    </>
                  ) : (
                    `${path} (not in this project)`
                  )}
                </List.Item>
              )
            })}
          </List>
        </div>
      )}
      {lists
        .filter(([, items]) => items.length > 0)
        .map(([name, items]) => (
          <div key={name}>
            <Text size="sm" fw={600}>
              {name}
            </Text>
            <Text size="sm" style={{ overflowWrap: 'anywhere' }}>
              {items.join(', ')}
            </Text>
          </div>
        ))}
      <Text size="xs" c="dimmed">
        An export contains neither schedules nor queues. Look for them in the Control Room.
      </Text>
    </Stack>
  )
}

function Acceptance({ detail, canAccept }: { detail: MigrationBotDetail; canAccept: boolean }) {
  const tenantId = useTenantId()
  const api = useApi()
  const { bot } = detail
  const [comment, setComment] = useState('')
  const [stopped, setStopped] = useState(false)
  const [reason, setReason] = useState('')
  const step = useActionMutation({
    action: ({ path, body }: { path: string; body: unknown }) => api.post<MigrationBotDetail>(tenantApi(tenantId, `/migration-bots/${bot.id}/${path}`), body),
    invalidate: [['tenant', tenantId, 'migration-bots'], ['tenant', tenantId, 'migration-projects']],
    onSuccess: () => {
      setComment('')
      setStopped(false)
      setReason('')
    },
  })
  const current = bot.acceptedVersion !== null && bot.acceptedVersion === bot.versionNumber
  return (
    <Stack maw={720}>
      <Card withBorder>
        <Stack>
          <Text fw={600}>1. Accept a version</Text>
          {current ? (
            <Text size="sm">Version {bot.acceptedVersion} is accepted. It may run in production.</Text>
          ) : (
            <>
              {bot.acceptedVersion !== null && <Text size="sm">Version {bot.acceptedVersion} is accepted. The newer version {bot.versionNumber} is not.</Text>}
              {detail.acceptanceProblems.length > 0 ? (
                <Alert color="yellow" title="Not possible yet">
                  <List size="sm">
                    {detail.acceptanceProblems.map((p) => (
                      <List.Item key={p}>{p}</List.Item>
                    ))}
                  </List>
                </Alert>
              ) : (
                <>
                  <Text size="sm">All agreed tests have passed with version {bot.versionNumber}.</Text>
                  {canAccept && (
                    <>
                      <Textarea label="Comment" autosize value={comment} onChange={(e) => setComment(e.currentTarget.value)} />
                      <Button style={{ alignSelf: 'flex-start' }} loading={step.isPending} onClick={() => step.mutate({ path: 'acceptance', body: { versionNumber: bot.versionNumber, comment } })}>
                        Accept version {bot.versionNumber} for production
                      </Button>
                    </>
                  )}
                </>
              )}
            </>
          )}
        </Stack>
      </Card>
      <Card withBorder>
        <Stack>
          <Text fw={600}>2. Take over from the original</Text>
          {bot.status === 'LIVE' ? (
            <Text size="sm">The migrated automation does the work now.</Text>
          ) : bot.status !== 'ACCEPTED' ? (
            <Text size="sm" c="dimmed">
              After the acceptance.
            </Text>
          ) : (
            canAccept && (
              <>
                <Text size="sm">Stop the bot and its schedules in the Control Room first, and create the triggers here. Otherwise the same work is done twice or not at all.</Text>
                <Checkbox label="The original no longer runs" checked={stopped} onChange={(e) => setStopped(e.currentTarget.checked)} />
                <Button style={{ alignSelf: 'flex-start' }} disabled={!stopped} loading={step.isPending} onClick={() => step.mutate({ path: 'cutover', body: { originalStopped: stopped } })}>
                  Take over
                </Button>
              </>
            )
          )}
        </Stack>
      </Card>
      {(bot.status === 'LIVE' || bot.status === 'ACCEPTED') && canAccept && (
        <Card withBorder>
          <Stack>
            <Text fw={600}>Back to the original</Text>
            <Text size="sm">Withdraws the acceptance, so the migrated automation no longer runs in production. Start the original again in the Control Room.</Text>
            <TextInput label="Reason" value={reason} onChange={(e) => setReason(e.currentTarget.value)} />
            <Button color="red" variant="light" style={{ alignSelf: 'flex-start' }} disabled={!reason.trim()} loading={step.isPending} onClick={() => step.mutate({ path: 'rollback', body: { reason } })}>
              Roll back
            </Button>
          </Stack>
        </Card>
      )}
    </Stack>
  )
}

export function MigrationBotPage() {
  const tenantId = useTenantId()
  const { migrationId = '', botId = '' } = useParams()
  const api = useApi()
  const { permissions } = useAccess(tenantId)
  const [asking, setAsking] = useState<'replace' | 'exclude' | null>(null)
  const [reason, setReason] = useState('')
  const detail = useQuery({
    queryKey: ['tenant', tenantId, 'migration-bots', botId],
    queryFn: () => api.get<MigrationBotDetail>(tenantApi(tenantId, `/migration-bots/${botId}`)),
    refetchInterval: 15_000,
  })
  const project = useProject(tenantId, migrationId)
  const invalidate = [['tenant', tenantId, 'migration-bots'], ['tenant', tenantId, 'migration-projects'], ['tenant', tenantId, 'automations']]
  const convert = useActionMutation({
    action: (replaceChanges: boolean) => api.post<MigrationBotDetail>(tenantApi(tenantId, `/migration-bots/${botId}/conversion`), { replaceChanges }),
    invalidate,
    successMessage: (d) => (d.openPoints ? `Converted; ${many(d.openPoints, 'point is', 'points are')} to be built in the Studio` : 'Converted completely'),
    onSuccess: () => setAsking(null),
  })
  const exclude = useActionMutation({
    action: (excluded: boolean) => api.put<void>(tenantApi(tenantId, `/migration-bots/${botId}/exclusion`), { excluded, reason }),
    invalidate,
    onSuccess: () => setAsking(null),
  })
  return (
    <QueryState query={detail} page="Migrated bot">
      {(d) => {
        const { bot } = d
        const canManage = permissions.canAnywhere('migration:manage')
        const canAccept = permissions.canAnywhere('migration:accept')
        const excluded = bot.status === 'EXCLUDED'
        return (
          <>
            <Breadcrumbs mb="xs">
              <Anchor component={Link} to={`/t/${tenantId}/migration`} size="sm">
                Migration
              </Anchor>
              <Anchor component={Link} to={`/t/${tenantId}/migration/${migrationId}`} size="sm">
                {project.data?.project.name ?? 'Project'}
              </Anchor>
            </Breadcrumbs>
            <PageHeader
              title={bot.name}
              description={bot.path}
              actions={
                <>
                  {canManage && (
                    <Button variant="default" onClick={() => (excluded ? exclude.mutate(false) : setAsking('exclude'))}>
                      {excluded ? 'Migrate after all' : 'Do not migrate'}
                    </Button>
                  )}
                  {canManage && !excluded && (
                    <Button variant={bot.automationId ? 'default' : 'filled'} loading={convert.isPending} onClick={() => (d.changedSinceConversion ? setAsking('replace') : convert.mutate(false))}>
                      {bot.automationId ? 'Convert again' : 'Convert'}
                    </Button>
                  )}
                  {bot.automationId && (
                    <Button component={Link} to={`/t/${tenantId}/automations/${bot.automationId}/studio`}>
                      Open in the Studio
                    </Button>
                  )}
                </>
              }
            />
            <Group mb="md" align="flex-start">
              <StatusBadge value={bot.status} />
              <RiskBadge risk={bot.risk} />
              <LineBar lines={bot.lines} />
            </Group>
            {bot.risk.reasons.length > 0 && (
              <Text size="sm" mb="md">
                Risk: {bot.risk.reasons.join('; ')}.
              </Text>
            )}
            {d.inventory.secrets.length > 0 && (
              <Alert color="red" mb="md" title="The bot held secrets as plain text">
                <Text size="sm">They were removed here. Create credentials instead, and change the secrets, because everybody who can open the bot can read them.</Text>
                <List size="sm">
                  {d.inventory.secrets.map((s) => (
                    <List.Item key={s}>{s}</List.Item>
                  ))}
                </List>
              </Alert>
            )}
            {d.openPoints !== null && (d.openPoints > 0 || d.draftErrors.length > 0) && (
              <Alert color="yellow" mb="md" title={d.openPoints > 0 ? `${many(d.openPoints, 'open point')} in the workflow` : 'The workflow is not valid yet'}>
                <Text size="sm">Replace every open point in the Studio, then publish the workflow.</Text>
                {d.draftErrors.map((e) => (
                  <Text key={e} size="sm">
                    {e}
                  </Text>
                ))}
              </Alert>
            )}
            <Tabs defaultValue="lines" keepMounted={false}>
              <Tabs.List mb="md">
                <Tabs.Tab value="lines">Lines</Tabs.Tab>
                <Tabs.Tab value="facts">Inventory</Tabs.Tab>
                <Tabs.Tab value="tests">Tests</Tabs.Tab>
                <Tabs.Tab value="acceptance">Acceptance</Tabs.Tab>
                <Tabs.Tab value="history">History</Tabs.Tab>
              </Tabs.List>
              <Tabs.Panel value="lines">
                <Lines detail={d} />
              </Tabs.Panel>
              <Tabs.Panel value="facts">
                <Facts detail={d} projectId={bot.projectId} />
              </Tabs.Panel>
              <Tabs.Panel value="tests">
                <MigrationTests detail={d} canManage={canManage} canAccept={canAccept} />
              </Tabs.Panel>
              <Tabs.Panel value="acceptance">
                <Acceptance detail={d} canAccept={canAccept} />
              </Tabs.Panel>
              <Tabs.Panel value="history">
                <MigrationHistory projectId={bot.projectId} botId={bot.id} />
              </Tabs.Panel>
            </Tabs>
            <Modal opened={asking === 'replace'} onClose={() => setAsking(null)} title="Convert again?">
              <Stack>
                <Text size="sm">Somebody has changed the workflow since the conversion. Converting again discards these changes. Published versions stay.</Text>
                <Group justify="flex-end">
                  <Button variant="default" onClick={() => setAsking(null)}>
                    Keep the changes
                  </Button>
                  <Button color="red" loading={convert.isPending} onClick={() => convert.mutate(true)}>
                    Discard and convert
                  </Button>
                </Group>
              </Stack>
            </Modal>
            <Modal opened={asking === 'exclude'} onClose={() => setAsking(null)} title="Do not migrate this bot">
              <Stack>
                <TextInput label="Reason" description="For example: nobody uses it any more." value={reason} onChange={(e) => setReason(e.currentTarget.value)} />
                <Group justify="flex-end">
                  <Button variant="default" onClick={() => setAsking(null)}>
                    Cancel
                  </Button>
                  <Button disabled={!reason.trim()} loading={exclude.isPending} onClick={() => exclude.mutate(true)}>
                    Leave it out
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
