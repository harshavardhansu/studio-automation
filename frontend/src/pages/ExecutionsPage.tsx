import { Group, MultiSelect, Pagination, Select, Text } from '@mantine/core'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { useSearchParams } from 'react-router'
import { useApi } from '../api/client'
import { tenantApi, useTenantId } from '../api/hooks'
import type { Automation, Execution, Page } from '../api/types'
import { EXECUTION_STATUSES } from '../components/executions'
import { EmptyState, PageHeader, QueryState } from '../components/common'
import { many } from '../components/helpers'
import { ExecutionTable } from '../components/ExecutionTable'

export function ExecutionsPage() {
  const tenantId = useTenantId()
  const api = useApi()
  const [params, setParams] = useSearchParams()
  const [page, setPage] = useState(0)
  const statuses = params.getAll('status')
  const automationId = params.get('automationId')

  const automations = useQuery({
    queryKey: ['tenant', tenantId, 'automations', 'all'],
    queryFn: () => api.get<Page<Automation>>(tenantApi(tenantId, '/automations?size=200')),
  })
  const query = new URLSearchParams()
  statuses.forEach((s) => query.append('status', s))
  if (automationId) query.set('automationId', automationId)
  query.set('page', String(page))
  query.set('size', '50')
  const executions = useQuery({
    queryKey: ['tenant', tenantId, 'executions', query.toString()],
    queryFn: () => api.get<Page<Execution>>(tenantApi(tenantId, `/executions?${query.toString()}`)),
    refetchInterval: 5000,
  })

  const update = (key: string, values: string[]) => {
    const next = new URLSearchParams(params)
    next.delete(key)
    values.forEach((v) => next.append(key, v))
    setParams(next)
    setPage(0)
  }

  return (
    <>
      <PageHeader title="Executions" description="Every run of a published automation version, newest first. Refreshes every 5 seconds." />
      <Group mb="md" align="flex-end">
        <Select
          placeholder="All automations"
          data={(automations.data?.items ?? []).map((a) => ({ value: a.id, label: a.name }))}
          value={automationId}
          onChange={(v) => update('automationId', v ? [v] : [])}
          clearable
          searchable
          w={260}
        />
        <MultiSelect
          placeholder={statuses.length ? undefined : 'All statuses'}
          data={EXECUTION_STATUSES.map((s) => ({ value: s, label: s.replaceAll('_', ' ') }))}
          value={statuses}
          onChange={(v) => update('status', v)}
          clearable
          w={360}
        />
      </Group>
      <QueryState query={executions}>
        {(p) =>
          p.items.length === 0 ? (
            <EmptyState>No executions match. Run a published automation from its page.</EmptyState>
          ) : (
            <>
              <ExecutionTable tenantId={tenantId} items={p.items} />
              <Group justify="space-between" mt="md">
                <Text size="sm" c="dimmed">
                  {many(p.totalItems, 'execution')}
                </Text>
                {p.totalItems > p.size && (
                  <Pagination total={Math.ceil(p.totalItems / p.size)} value={page + 1} onChange={(n) => setPage(n - 1)} />
                )}
              </Group>
            </>
          )
        }
      </QueryState>
    </>
  )
}
