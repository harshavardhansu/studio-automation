import { Accordion, Progress, Select, Stack, Table, Text } from '@mantine/core'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { useApi } from '../api/client'
import { tenantApi, useAccess, useTenantId } from '../api/hooks'
import type { Assistant, Connection, ModelUsage } from '../api/types'
import { EmptyState, PageHeader, QueryState } from '../components/common'

function Usage() {
  const tenantId = useTenantId()
  const api = useApi()
  const [months, setMonths] = useState('1')
  const [current] = useState(() => new Date().toISOString().slice(0, 7))
  const usage = useQuery({
    queryKey: ['tenant', tenantId, 'model-usage', months],
    queryFn: () => api.get<ModelUsage[]>(tenantApi(tenantId, `/model-usage?months=${months}`)),
  })
  const connections = useQuery({
    queryKey: ['tenant', tenantId, 'connections'],
    queryFn: () => api.get<Connection[]>(tenantApi(tenantId, '/connections')),
  })
  const budgets = (connections.data ?? []).filter((c) => c.connector === 'ai' && c.config.monthlyBudget)
  const spent = (id: string) => (usage.data ?? []).filter((u) => u.connectionId === id && u.month === current).reduce((sum, u) => sum + Number(u.cost ?? 0), 0)
  return (
    <Stack>
      <Select label="Period" w={220} data={[{ value: '1', label: 'This month' }, { value: '3', label: 'Last 3 months' }, { value: '12', label: 'Last 12 months' }]} value={months} onChange={(v) => setMonths(v ?? '1')} allowDeselect={false} />
      {budgets.map((c) => {
        const budget = Number(c.config.monthlyBudget)
        const share = budget > 0 ? (100 * spent(c.id)) / budget : 100
        return (
          <div key={c.id}>
            <Text size="sm">
              {c.name}: {spent(c.id).toFixed(2)} of {budget.toFixed(2)} used this month
            </Text>
            <Progress value={Math.min(share, 100)} color={share >= 100 ? 'red' : share >= 80 ? 'orange' : 'green'} aria-label={`Budget of ${c.name}`} />
          </div>
        )
      })}
      <QueryState query={usage}>
        {(rows) =>
          rows.length === 0 ? (
            <EmptyState>No language model was used in this period.</EmptyState>
          ) : (
            <Table.ScrollContainer minWidth={720}>
              <Table striped>
                <Table.Thead>
                  <Table.Tr>
                    <Table.Th>Month (UTC)</Table.Th>
                    <Table.Th>Connection</Table.Th>
                    <Table.Th>Model that answered</Table.Th>
                    <Table.Th>Used for</Table.Th>
                    <Table.Th ta="right">Answers</Table.Th>
                    <Table.Th ta="right">Input tokens</Table.Th>
                    <Table.Th ta="right">Output tokens</Table.Th>
                    <Table.Th ta="right">Cost</Table.Th>
                  </Table.Tr>
                </Table.Thead>
                <Table.Tbody>
                  {rows.map((u, i) => (
                    <Table.Tr key={i}>
                      <Table.Td>{u.month}</Table.Td>
                      <Table.Td>{u.connectionName}</Table.Td>
                      <Table.Td>{u.model}</Table.Td>
                      <Table.Td>{u.purpose}</Table.Td>
                      <Table.Td ta="right">{u.answers.toLocaleString()}</Table.Td>
                      <Table.Td ta="right">{u.inputTokens.toLocaleString()}</Table.Td>
                      <Table.Td ta="right">{u.outputTokens.toLocaleString()}</Table.Td>
                      <Table.Td ta="right">
                        {u.cost === null ? 'unknown' : Number(u.cost).toFixed(4)}
                        {u.cost !== null && u.answersWithoutPrice > 0 && ` + ${u.answersWithoutPrice} without price`}
                      </Table.Td>
                    </Table.Tr>
                  ))}
                </Table.Tbody>
              </Table>
            </Table.ScrollContainer>
          )
        }
      </QueryState>
      <Text size="xs" c="dimmed">
        Costs are computed with the prices on the connection at the time of each answer. Your provider's invoice decides.
      </Text>
    </Stack>
  )
}

const PARTS: [keyof Assistant, string][] = [
  ['sees', 'Is shown'],
  ['tools', 'Can do'],
  ['permission', 'Who may ask'],
  ['delivers', 'Delivers'],
  ['checks', 'How answers are checked'],
  ['onFailure', 'If it fails'],
  ['recorded', 'What is recorded'],
]

export function AiPage() {
  const tenantId = useTenantId()
  const api = useApi()
  const { permissions } = useAccess(tenantId)
  const assistants = useQuery({
    queryKey: ['tenant', tenantId, 'assistants'],
    queryFn: () => api.get<Assistant[]>(tenantApi(tenantId, '/assistants')),
    staleTime: Infinity,
  })
  return (
    <>
      <PageHeader title="AI" description="Where language models are used, what they may do, and what they cost. Models are connected on the Connections page." />
      <Stack gap="xl">
        <div>
          <Text fw={600} mb="xs">
            Assistants
          </Text>
          <QueryState query={assistants}>
            {(items) => (
              <Accordion variant="separated">
                {items.map((a) => (
                  <Accordion.Item key={a.key} value={a.key}>
                    <Accordion.Control>
                      <Text fw={500}>{a.name}</Text>
                      <Text size="sm" c="dimmed">
                        {a.purpose}
                      </Text>
                    </Accordion.Control>
                    <Accordion.Panel>
                      <Table>
                        <Table.Tbody>
                          {PARTS.map(([part, label]) => (
                            <Table.Tr key={part}>
                              <Table.Td w={200}>{label}</Table.Td>
                              <Table.Td>{a[part]}</Table.Td>
                            </Table.Tr>
                          ))}
                        </Table.Tbody>
                      </Table>
                    </Accordion.Panel>
                  </Accordion.Item>
                ))}
              </Accordion>
            )}
          </QueryState>
        </div>
        {permissions.can('connection:read') && (
          <div>
            <Text fw={600} mb="xs">
              Use and cost
            </Text>
            <Usage />
          </div>
        )}
      </Stack>
    </>
  )
}
