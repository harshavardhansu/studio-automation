import { Group, Pagination, SegmentedControl, Select } from '@mantine/core'
import { useQuery } from '@tanstack/react-query'
import { useSearchParams } from 'react-router'
import { useApi } from '../api/client'
import type { Release } from '../api/governance'
import { tenantApi, useAccess, useTenantId } from '../api/hooks'
import type { Environment, Page } from '../api/types'
import { EmptyState, PageHeader, QueryState } from '../components/common'
import { ReleaseModal, ReleaseTable } from '../components/releases'

const SIZE = 25

export function ReleasesPage() {
  const tenantId = useTenantId()
  const api = useApi()
  const { permissions } = useAccess(tenantId)
  const [params, setParams] = useSearchParams()
  const set = (changes: Record<string, string | null>) => {
    const next = new URLSearchParams(params)
    for (const [key, value] of Object.entries(changes)) {
      if (value) next.set(key, value)
      else next.delete(key)
    }
    setParams(next, { replace: true })
  }
  const status = params.get('status') ?? 'REQUESTED'
  const environment = params.get('environment')
  const page = Number(params.get('page') ?? '1')
  const open = params.get('release')
  const releases = useQuery({
    queryKey: ['tenant', tenantId, 'releases', status, environment, page],
    queryFn: () =>
      api.get<Page<Release>>(
        tenantApi(tenantId, `/releases?page=${page - 1}&size=${SIZE}${status === 'ALL' ? '' : `&status=${status}`}${environment ? `&environmentId=${environment}` : ''}`),
      ),
  })
  const environments = useQuery({
    queryKey: ['tenant', tenantId, 'environments'],
    queryFn: () => api.get<Environment[]>(tenantApi(tenantId, '/environments')),
    enabled: permissions.can('environment:read'),
  })
  return (
    <>
      <PageHeader title="Releases" description="Which version of an automation runs in an environment, and who agreed to it. Ask for a release on the page of an automation." />
      <Group mb="md">
        <SegmentedControl
          data={[
            { value: 'REQUESTED', label: 'To approve' },
            { value: 'ACTIVE', label: 'Released now' },
            { value: 'ALL', label: 'All' },
          ]}
          value={status}
          onChange={(value) => set({ status: value, page: null })}
        />
        <Select
          placeholder="Every environment"
          clearable
          data={(environments.data ?? []).map((e) => ({ value: e.id, label: e.name }))}
          value={environment}
          onChange={(value) => set({ environment: value, page: null })}
        />
      </Group>
      <QueryState query={releases}>
        {(p) => (
          <>
            {p.items.length === 0 ? (
              <EmptyState>{status === 'REQUESTED' ? 'Nothing waits for an approval.' : 'No releases.'}</EmptyState>
            ) : (
              <ReleaseTable items={p.items} onOpen={(id) => set({ release: id })} />
            )}
            {p.totalItems > SIZE && <Pagination mt="md" total={Math.ceil(p.totalItems / SIZE)} value={page} onChange={(n) => set({ page: String(n) })} />}
          </>
        )}
      </QueryState>
      {open && <ReleaseModal tenantId={tenantId} releaseId={open} onClose={() => set({ release: null })} />}
    </>
  )
}
