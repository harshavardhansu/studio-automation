import { Button, Group, Menu, Select, Switch, TextInput } from '@mantine/core'
import { useDebouncedValue } from '@mantine/hooks'
import { useSearchParams } from 'react-router'
import { useApi } from '../api/client'
import { tenantApi, useTenantId } from '../api/hooks'
import { AuditTable } from '../components/AuditTable'
import { PageHeader } from '../components/common'

const FILTERS = ['q', 'action', 'resourceType', 'resourceId', 'outcome', 'security'] as const

/** The start of a day in the browser's time zone; ``next``: of the day after. */
function instant(day: string, next = false): string {
  const at = new Date(`${day}T00:00:00`)
  if (next) at.setDate(at.getDate() + 1)
  return at.toISOString()
}

export function AuditPage() {
  const tenantId = useTenantId()
  const api = useApi()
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
  if (current.get('from')) filters.set('from', instant(current.get('from')!))
  if (current.get('to')) filters.set('to', instant(current.get('to')!, true))
  const download = (format: string) => void api.download(tenantApi(tenantId, `/audit-events/export?format=${format}&${filters}`), `audit.${format}`)

  return (
    <>
      <PageHeader
        title="Audit history"
        description="Every change and access decision in this tenant."
        actions={
          <Menu>
            <Menu.Target>
              <Button variant="default">Export</Button>
            </Menu.Target>
            <Menu.Dropdown>
              <Menu.Item onClick={() => download('csv')}>For a spreadsheet (CSV)</Menu.Item>
              <Menu.Item onClick={() => download('jsonl')}>With checksums, to verify (JSON lines)</Menu.Item>
            </Menu.Dropdown>
          </Menu>
        }
      />
      <Group mb="md" gap="sm" wrap="wrap">
        <TextInput placeholder="Search in everything" value={params.get('q') ?? ''} onChange={(e) => set('q', e.currentTarget.value)} w={220} />
        <TextInput type="date" aria-label="From day" value={params.get('from') ?? ''} onChange={(e) => set('from', e.currentTarget.value)} />
        <TextInput type="date" aria-label="To day" value={params.get('to') ?? ''} onChange={(e) => set('to', e.currentTarget.value)} />
        <Switch label="Security events only" checked={params.get('security') === 'true'} onChange={(e) => set('security', e.currentTarget.checked ? 'true' : null)} />
      </Group>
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
