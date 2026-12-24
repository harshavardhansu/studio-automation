import { Alert, Anchor, Badge, Button, Card, Group, Menu, SegmentedControl, Select, SimpleGrid, Stack, Table, Text, TextInput, Title } from '@mantine/core'
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { useState, type ReactNode } from 'react'
import { Link, useSearchParams } from 'react-router'
import { useApi } from '../api/client'
import { tenantApi, useAccess, useTenantId } from '../api/hooks'
import { lastDays, money, seconds, type AutomationFigures, type Insights } from '../api/insights'
import type { Automation, Environment, Page, Workspace } from '../api/types'
import { BusinessCaseModal, RatesModal } from '../components/assumptions'
import { DayColumns, RowBar, StatTile } from '../components/charts'
import { EmptyState, PageHeader, QueryState } from '../components/common'
import { formatDateTime } from '../components/helpers'

const PERIODS = ['7', '30', '90', '365']
const number = (n: number) => n.toLocaleString()

function difference(now: number | null, before: number | null, digits = 0): number | null {
  if (now === null || before === null) return null
  return Number((now - before).toFixed(digits))
}

function Section({ title, note, right, children }: { title: string; note?: string; right?: ReactNode; children: ReactNode }) {
  return (
    <Card withBorder padding="lg">
      <Group justify="space-between" align="flex-start" mb="sm" wrap="nowrap">
        <div>
          <Title order={4}>{title}</Title>
          {note && (
            <Text size="xs" c="dimmed">
              {note}
            </Text>
          )}
        </div>
        {right}
      </Group>
      {children}
    </Card>
  )
}

const numeric = { fontVariantNumeric: 'tabular-nums' } as const

export function InsightsPage() {
  const tenantId = useTenantId()
  const api = useApi()
  const { permissions } = useAccess(tenantId)
  const [params, setParams] = useSearchParams()
  const [editing, setEditing] = useState<'rates' | { id: string; name: string } | null>(null)
  const set = (changes: Record<string, string | null>) => {
    const next = new URLSearchParams(params)
    for (const [key, value] of Object.entries(changes)) {
      if (value) next.set(key, value)
      else next.delete(key)
    }
    setParams(next, { replace: true })
  }
  const days = params.get('days') ?? '30'
  const custom = days === 'custom'
  const [first, last] = custom ? [params.get('from') ?? lastDays(30)[0], params.get('to') ?? lastDays(30)[1]] : lastDays(Number(days))
  const query = new URLSearchParams({ from: first, to: last, timeZone: Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC' })
  for (const [name, key] of [['workspaceId', 'workspace'], ['environmentId', 'environment'], ['automationId', 'automation']]) {
    const value = params.get(key)
    if (value) query.set(name, value)
  }
  const insights = useQuery({
    queryKey: ['tenant', tenantId, 'insights', query.toString()],
    queryFn: () => api.get<Insights>(tenantApi(tenantId, `/insights?${query}`)),
    placeholderData: keepPreviousData,
  })
  const workspaces = useQuery({ queryKey: ['tenant', tenantId, 'workspaces'], queryFn: () => api.get<Workspace[]>(tenantApi(tenantId, '/workspaces')) })
  const environments = useQuery({
    queryKey: ['tenant', tenantId, 'environments'],
    queryFn: () => api.get<Environment[]>(tenantApi(tenantId, '/environments')),
    enabled: permissions.can('environment:read'),
  })
  const automations = useQuery({
    queryKey: ['tenant', tenantId, 'automations', 'all'],
    queryFn: () => api.get<Page<Automation>>(tenantApi(tenantId, '/automations?size=200')),
  })
  const canEnter = permissions.canAnywhere('insight:manage')
  const download = (what: string) => void api.download(tenantApi(tenantId, `/insights/export?what=${what}&${query}`), `${what}.csv`)

  return (
    <>
      <PageHeader
        title="Insights"
        description="Counted from what the platform recorded. Costs and estimates are marked as such."
        actions={
          <>
            <Menu>
              <Menu.Target>
                <Button variant="default">Export</Button>
              </Menu.Target>
              <Menu.Dropdown>
                {[['automations', 'Automations'], ['days', 'Days'], ['failures', 'Failures'], ['queues', 'Queues'], ['workers', 'Workers']].map(([what, label]) => (
                  <Menu.Item key={what} onClick={() => download(what)}>
                    {label} (CSV)
                  </Menu.Item>
                ))}
              </Menu.Dropdown>
            </Menu>
            {permissions.can('insight:manage') && (
              <Button variant="default" onClick={() => setEditing('rates')}>
                Cost rates
              </Button>
            )}
          </>
        }
      />
      <Group mb="md" gap="sm">
        <SegmentedControl
          data={[...PERIODS.map((d) => ({ value: d, label: d === '365' ? '1 year' : `${d} days` })), { value: 'custom', label: 'Other' }]}
          value={days}
          onChange={(value) => set(value === 'custom' ? { days: value, from: first, to: last } : { days: value, from: null, to: null })}
        />
        {custom && (
          <>
            <TextInput type="date" aria-label="First day" value={first} onChange={(e) => e.currentTarget.value && set({ from: e.currentTarget.value })} />
            <TextInput type="date" aria-label="Last day" value={last} onChange={(e) => e.currentTarget.value && set({ to: e.currentTarget.value })} />
          </>
        )}
        <Select placeholder="Every workspace" clearable data={(workspaces.data ?? []).map((w) => ({ value: w.id, label: w.name }))} value={params.get('workspace')} onChange={(v) => set({ workspace: v })} />
        <Select placeholder="Every environment" clearable data={(environments.data ?? []).map((e) => ({ value: e.id, label: e.name }))} value={params.get('environment')} onChange={(v) => set({ environment: v })} />
        <Select placeholder="Every automation" clearable searchable data={(automations.data?.items ?? []).map((a) => ({ value: a.id, label: a.name }))} value={params.get('automation')} onChange={(v) => set({ automation: v })} />
      </Group>
      <QueryState query={insights}>
        {(d) => (
          <div style={{ opacity: insights.isPlaceholderData ? 0.5 : 1 }}>
            {d.totals.executions === 0 && d.queues.length === 0 ? (
              <EmptyState>No executions in this period.</EmptyState>
            ) : (
              <Figures tenantId={tenantId} d={d} canEnter={canEnter} onEstimate={(id, name) => setEditing({ id, name })} />
            )}
          </div>
        )}
      </QueryState>
      {editing === 'rates' && <RatesModal tenantId={tenantId} rates={insights.data?.rates ?? null} onClose={() => setEditing(null)} />}
      {editing && editing !== 'rates' && <BusinessCaseModal tenantId={tenantId} automationId={editing.id} name={editing.name} onClose={() => setEditing(null)} />}
    </>
  )
}

function Figures({ tenantId, d, canEnter, onEstimate }: { tenantId: string; d: Insights; canEnter: boolean; onEstimate: (id: string, name: string) => void }) {
  const [asTable, setAsTable] = useState(false)
  const t = d.totals
  const currency = d.rates?.currency ?? 'EUR'
  const mostTime = Math.max(...d.automations.map((a) => a.workerSeconds), 1)
  const mostFailures = Math.max(...d.failures.map((f) => f.count), 1)
  return (
    <Stack gap="lg">
      <SimpleGrid cols={{ base: 2, md: 5 }}>
        <StatTile label="Executions" value={number(t.executions)} change={difference(t.executions, d.before.executions)} note={t.open ? `${t.open} not finished` : undefined} />
        <StatTile label="Success rate" value={t.successRate === null ? '—' : `${t.successRate} %`} change={difference(t.successRate, d.before.successRate, 1)} good="up" note="without cancelled ones" />
        <StatTile label="Failed or unclear" value={number(t.failed + t.unclear)} change={difference(t.failed + t.unclear, d.before.failed + d.before.unclear)} good="down" />
        <StatTile label="Usual run time" value={seconds(t.runMedian)} note={`95 % within ${seconds(t.runP95)}`} />
        <StatTile label="Usual wait before the start" value={seconds(t.waitMedian)} note={`95 % within ${seconds(t.waitP95)}`} />
      </SimpleGrid>

      <Section
        title="Executions per day"
        note={`By the day they were created, ${d.timeZone}`}
        right={
          <Button size="xs" variant="subtle" onClick={() => setAsTable(!asTable)}>
            {asTable ? 'Show as chart' : 'Show as table'}
          </Button>
        }
      >
        <DayColumns days={d.days} asTable={asTable} />
      </Section>

      <Section title="Automations">
        <Table.ScrollContainer minWidth={900}>
          <Table striped style={numeric}>
            <Table.Thead>
              <Table.Tr>
                <Table.Th>Automation</Table.Th>
                <Table.Th ta="right">Executions</Table.Th>
                <Table.Th ta="right">Success rate</Table.Th>
                <Table.Th ta="right">Usual run time</Table.Th>
                <Table.Th ta="right">95 % within</Table.Th>
                <Table.Th w={200}>Time of workers</Table.Th>
                <Table.Th ta="right">Cost per execution</Table.Th>
                <Table.Th />
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {d.automations.slice(0, 50).map((a: AutomationFigures) => (
                <Table.Tr key={a.automationId}>
                  <Table.Td>
                    <Anchor component={Link} to={`/t/${tenantId}/automations/${a.automationId}`} size="sm">
                      {a.name}
                    </Anchor>
                  </Table.Td>
                  <Table.Td ta="right">{number(a.executions)}</Table.Td>
                  <Table.Td ta="right">{a.successRate === null ? '—' : `${a.successRate} %`}</Table.Td>
                  <Table.Td ta="right">{seconds(a.runMedian)}</Table.Td>
                  <Table.Td ta="right">{seconds(a.runP95)}</Table.Td>
                  <Table.Td>
                    {a.workerSeconds > 0 ? (
                      <Group wrap="nowrap" gap="xs">
                        <Text size="sm" w={80} ta="right">
                          {seconds(a.workerSeconds)}
                        </Text>
                        <div style={{ flex: 1 }}>
                          <RowBar share={(100 * a.workerSeconds) / mostTime} label={`${a.name}: ${seconds(a.workerSeconds)}`} />
                        </div>
                      </Group>
                    ) : (
                      <Text size="sm" c="dimmed">
                        none
                      </Text>
                    )}
                  </Table.Td>
                  <Table.Td ta="right">{a.cost ? money(a.cost.perExecution, currency) : '—'}</Table.Td>
                  <Table.Td>
                    {canEnter && (
                      <Button size="xs" variant="subtle" onClick={() => onEstimate(a.automationId, a.name)}>
                        Savings
                      </Button>
                    )}
                  </Table.Td>
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
        </Table.ScrollContainer>
      </Section>

      <Section title="Why executions fail" note="The same error of the same activity counts as one cause">
        {d.failures.length === 0 ? (
          <EmptyState>No failures in this period.</EmptyState>
        ) : (
          <Table.ScrollContainer minWidth={800}>
            <Table striped style={numeric}>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Cause</Table.Th>
                  <Table.Th>Automation</Table.Th>
                  <Table.Th w={220}>Executions</Table.Th>
                  <Table.Th ta="right">Period before</Table.Th>
                  <Table.Th>Last time</Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {d.failures.slice(0, 15).map((f) => (
                  <Table.Tr key={`${f.automationId}${f.code}${f.activity}`}>
                    <Table.Td>
                      <Text size="sm">{f.code}</Text>
                      {f.activity && (
                        <Text size="xs" c="dimmed">
                          in {f.activity}
                        </Text>
                      )}
                    </Table.Td>
                    <Table.Td>{f.automationName}</Table.Td>
                    <Table.Td>
                      <Group wrap="nowrap" gap="xs">
                        <Text size="sm" w={40} ta="right">
                          {f.count}
                        </Text>
                        <div style={{ flex: 1 }}>
                          <RowBar bad share={(100 * f.count) / mostFailures} label={`${f.code}: ${f.count}`} />
                        </div>
                      </Group>
                    </Table.Td>
                    <Table.Td ta="right">{f.before}</Table.Td>
                    <Table.Td>
                      <Anchor component={Link} to={`/t/${tenantId}/executions/${f.exampleId}`} size="sm">
                        {formatDateTime(f.lastAt)}
                      </Anchor>
                    </Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          </Table.ScrollContainer>
        )}
      </Section>

      <SimpleGrid cols={{ base: 1, lg: 2 }}>
        {d.workers && (
          <Section title="Workers" note={d.workersMeasuredSince ? `Whole tenant. Online time is measured since ${formatDateTime(d.workersMeasuredSince)}.` : 'Whole tenant'}>
            {d.workers.length === 0 ? (
              <EmptyState>No worker was active.</EmptyState>
            ) : (
              <Table style={numeric}>
                <Table.Thead>
                  <Table.Tr>
                    <Table.Th>Worker</Table.Th>
                    <Table.Th w={190}>Busy while online</Table.Th>
                    <Table.Th ta="right">Tasks</Table.Th>
                    <Table.Th ta="right">Not succeeded</Table.Th>
                  </Table.Tr>
                </Table.Thead>
                <Table.Tbody>
                  {d.workers.map((w) => (
                    <Table.Tr key={w.workerId}>
                      <Table.Td>
                        <Anchor component={Link} to={`/t/${tenantId}/workers/${w.workerId}`} size="sm">
                          {w.name}
                        </Anchor>
                        {w.utilization !== null && (
                          <Text size="xs" c="dimmed">
                            {w.busyHours} of {w.onlineHours} h
                          </Text>
                        )}
                      </Table.Td>
                      <Table.Td>
                        {w.utilization === null ? (
                          'not measured'
                        ) : (
                          <Group wrap="nowrap" gap="xs">
                            <Text size="sm" w={55} ta="right">
                              {w.utilization} %
                            </Text>
                            <div style={{ flex: 1 }}>
                              <RowBar share={w.utilization} label={`${w.name}: busy ${w.utilization} percent of the time`} />
                            </div>
                          </Group>
                        )}
                      </Table.Td>
                      <Table.Td ta="right">{number(w.tasks)}</Table.Td>
                      <Table.Td ta="right">{number(w.failedTasks)}</Table.Td>
                    </Table.Tr>
                  ))}
                </Table.Tbody>
              </Table>
            )}
          </Section>
        )}
        <Section title="Work queues" note="Items added in this period">
          {d.queues.length === 0 ? (
            <EmptyState>No items were added.</EmptyState>
          ) : (
            <Table style={numeric}>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Queue</Table.Th>
                  <Table.Th ta="right">Added</Table.Th>
                  <Table.Th ta="right">Done</Table.Th>
                  <Table.Th ta="right">Failed</Table.Th>
                  <Table.Th ta="right">Usual wait</Table.Th>
                  <Table.Th ta="right">95 % within</Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {d.queues.map((q) => (
                  <Table.Tr key={q.queueId}>
                    <Table.Td>
                      <Anchor component={Link} to={`/t/${tenantId}/queues/${q.queueId}`} size="sm">
                        {q.name}
                      </Anchor>
                    </Table.Td>
                    <Table.Td ta="right">{number(q.added)}</Table.Td>
                    <Table.Td ta="right">{number(q.done)}</Table.Td>
                    <Table.Td ta="right">{number(q.failed)}</Table.Td>
                    <Table.Td ta="right">{seconds(q.waitMedian)}</Table.Td>
                    <Table.Td ta="right">{seconds(q.waitP95)}</Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          )}
        </Section>
      </SimpleGrid>

      {d.levels.length > 0 && (
        <Section title="Service levels" note="Executions on time in this period. The dashed line marks what was promised.">
          <Table style={numeric}>
            <Table.Tbody>
              {d.levels.map((l) => {
                const share = l.counted ? (100 * l.onTime) / l.counted : null
                return (
                  <Table.Tr key={l.levelId}>
                    <Table.Td>
                      {l.automationName}
                      <Text size="xs" c="dimmed">
                        {l.targetPercent} % within {l.maxMinutes} min{l.environmentName ? `, ${l.environmentName}` : ''}
                      </Text>
                    </Table.Td>
                    <Table.Td w={360}>
                      {share === null ? (
                        <Text size="sm" c="dimmed">
                          no executions
                        </Text>
                      ) : (
                        <Group wrap="nowrap" gap="xs">
                          <Text size="sm" w={110} ta="right">
                            {share.toFixed(1)} % of {l.counted}
                          </Text>
                          <div style={{ flex: 1 }}>
                            <RowBar share={share} target={l.targetPercent} bad={share < l.targetPercent} label={`${share.toFixed(1)} percent on time`} />
                          </div>
                        </Group>
                      )}
                    </Table.Td>
                  </Table.Tr>
                )
              })}
            </Table.Tbody>
          </Table>
        </Section>
      )}

      <Section title="Cost" note={d.rates ? `Measured time and use, multiplied by rates of ${d.rates.updatedBy}: ${d.rates.source}` : undefined}>
        {d.cost ? (
          <>
            <SimpleGrid cols={{ base: 2, md: 5 }}>
              <StatTile label="In this period" value={money(d.cost.total, currency)} />
              <StatTile label="Per execution" value={money(d.cost.perExecution, currency)} />
              <StatTile label="Per finished item" value={money(d.cost.perItem, currency)} note={`${number(d.itemsDone)} item(s)`} />
              <StatTile label="Workers" value={money(d.cost.worker, currency)} note={seconds(t.workerSeconds)} />
              <StatTile label="AI models" value={money(d.cost.ai, currency)} note={d.cost.platform !== null ? `platform ${money(d.cost.platform, currency)}` : undefined} />
            </SimpleGrid>
            {t.aiAnswersWithoutPrice > 0 && (
              <Text size="xs" c="orange" mt="xs">
                {t.aiAnswersWithoutPrice} answer(s) of AI models have no price, so they are missing here. Enter prices in the connection.
              </Text>
            )}
          </>
        ) : (
          <EmptyState>Unknown, because nobody has entered cost rates yet.</EmptyState>
        )}
      </Section>

      <Section title="Estimated savings" right={<Badge color="yellow">estimate</Badge>} note="Measured successes, multiplied by what people assumed. Months and years are projected from this period.">
        {d.estimates.length === 0 ? (
          <EmptyState>None, because nobody has entered what an automation saves.</EmptyState>
        ) : (
          <Table.ScrollContainer minWidth={900}>
            <Table striped style={numeric}>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Automation</Table.Th>
                  <Table.Th ta="right">Successes</Table.Th>
                  <Table.Th ta="right">Hours saved</Table.Th>
                  <Table.Th ta="right">Saved per month</Table.Th>
                  <Table.Th ta="right">Cost per month</Table.Th>
                  <Table.Th ta="right">Pays back after</Table.Th>
                  <Table.Th ta="right">Return in the first year</Table.Th>
                  <Table.Th>Assumption</Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {d.estimates.map((e) => (
                  <Table.Tr key={e.automationId}>
                    <Table.Td>{e.name}</Table.Td>
                    <Table.Td ta="right">{number(e.units)}</Table.Td>
                    <Table.Td ta="right">{number(e.hoursSaved)}</Table.Td>
                    <Table.Td ta="right">{money(e.monthSaved, currency)}</Table.Td>
                    <Table.Td ta="right">{money(e.monthCost, currency)}</Table.Td>
                    <Table.Td ta="right">{e.paybackMonths === null ? 'never' : `${e.paybackMonths} months`}</Table.Td>
                    <Table.Td ta="right">{e.yearRoi === null ? '—' : `${e.yearRoi} %`}</Table.Td>
                    <Table.Td>
                      <Text size="xs">
                        {e.assumption.minutesPerUnit} min per {e.assumption.unit === 'EXECUTION' ? 'execution' : 'item'} at {money(e.assumption.personHour, currency)} an hour
                      </Text>
                      <Text size="xs" c="dimmed">
                        {e.assumption.updatedBy}: {e.assumption.source}
                      </Text>
                    </Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          </Table.ScrollContainer>
        )}
        {d.estimates.length > 0 && !d.rates && (
          <Alert mt="sm" color="orange">
            No cost rates are entered, so the cost per month only holds what was entered with the assumption.
          </Alert>
        )}
      </Section>

      {d.migration && d.migration.length > 0 && (
        <Section title="Migration from Automation Anywhere" note="State today, not of this period">
          <Table style={numeric}>
            <Table.Thead>
              <Table.Tr>
                <Table.Th>Project</Table.Th>
                <Table.Th ta="right">Bots</Table.Th>
                <Table.Th ta="right">Converted</Table.Th>
                <Table.Th ta="right">Accepted</Table.Th>
                <Table.Th ta="right">Live</Table.Th>
                <Table.Th ta="right">Not migrated</Table.Th>
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {d.migration.map((m) => (
                <Table.Tr key={m.project}>
                  <Table.Td>{m.project}</Table.Td>
                  {[m.bots, m.converted, m.accepted, m.live, m.excluded].map((n, i) => (
                    <Table.Td key={i} ta="right">
                      {n}
                    </Table.Td>
                  ))}
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
        </Section>
      )}
    </Stack>
  )
}
