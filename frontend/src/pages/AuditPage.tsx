import { Group, Select, TextInput } from '@mantine/core'
import { useDebouncedValue } from '@mantine/hooks'
import { useSearchParams } from 'react-router'
import { tenantApi, useTenantId } from '../api/hooks'
import { AuditTable } from '../components/AuditTable'
import { PageHeader } from '../components/common'

const FILTERS = ['action', 'resourceType', 'resourceId', 'outcome'] as const

export function AuditPage() {
  const tenantId = useTenantId()
  const [params, setParams] = useSearchParams()
  const [debounced] = useDebouncedValue(params.toString(), 300)

  const set = (key: string, value: string | null) => {
    const next = new URLSearchParams(params)
    if (value) next.set(key, value)
    else next.delete(key)
    setParams(next, { replace: true })
  }
  const filters = new URLSearchParams()
  const current = new URLSearchParams(debounced)
  for (const key of FILTERS) {
    const value = current.get(key)?.trim()
    if (value) filters.set(key, key === 'action' ? value.toUpperCase() : value)
  }

  return (
    <>
      <PageHeader title="Audit history" description="Every change and access decision in this tenant." />
      <Group mb="md" gap="sm" wrap="wrap">
        <TextInput placeholder="Action, e.g. AUTOMATION_UPDATED" value={params.get('action') ?? ''} onChange={(e) => set('action', e.currentTarget.value)} w={260} />
        <TextInput placeholder="Resource type" value={params.get('resourceType') ?? ''} onChange={(e) => set('resourceType', e.currentTarget.value)} w={180} />
        <TextInput placeholder="Resource ID" value={params.get('resourceId') ?? ''} onChange={(e) => set('resourceId', e.currentTarget.value)} w={300} />
        <Select
          placeholder="Any outcome"
          clearable
          data={['SUCCESS', 'DENIED', 'FAILURE']}
          value={params.get('outcome')}
          onChange={(value) => set('outcome', value)}
          w={150}
        />
      </Group>
      <AuditTable key={filters.toString()} basePath={tenantApi(tenantId, '/audit-events')} filters={filters} queryKey={['tenant', tenantId]} />
    </>
  )
}
