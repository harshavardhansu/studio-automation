import { Alert, Anchor, Badge, Breadcrumbs, Button, Card, Group, Modal, Select, Stack, Table, Text } from '@mantine/core'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router'
import { errorMessage, useApi } from '../api/client'
import { tenantApi, useAccess, useTenantId } from '../api/hooks'
import type { DocumentComparison, DocumentDetail, DocumentReading, Page, StoredDocument } from '../api/types'
import { EmptyState, PageHeader, QueryState, StatusBadge, WideTable } from '../components/common'
import { Problems, ReadingValues } from '../components/documents'
import { formatDateTime, shown, useActionMutation } from '../components/helpers'
import { ProcessModal } from '../components/ProcessDocument'

function Compare({ document: d, onClose }: { document: StoredDocument | null; onClose: () => void }) {
  const tenantId = useTenantId()
  const api = useApi()
  const [other, setOther] = useState<string | null>(null)
  const candidates = useQuery({
    queryKey: ['tenant', tenantId, 'documents', 'comparable', d?.typeKey],
    queryFn: () => api.get<Page<StoredDocument>>(tenantApi(tenantId, `/documents?size=200${d?.typeKey ? `&typeKey=${d.typeKey}` : ''}`)),
    enabled: !!d,
  })
  const comparison = useQuery({
    queryKey: ['tenant', tenantId, 'documents', d?.id, 'comparison', other],
    queryFn: () => api.get<DocumentComparison>(tenantApi(tenantId, `/documents/${d!.id}/comparison/${other}`)),
    enabled: !!d && !!other,
  })
  return (
    <Modal opened={!!d} onClose={onClose} title={`Compare ${d?.name ?? ''}`} size="xl">
      <Stack>
        <Select label="With" searchable data={(candidates.data?.items ?? []).filter((x) => x.id !== d?.id).map((x) => ({ value: x.id, label: `${x.name} (${formatDateTime(x.createdAt)})` }))} value={other} onChange={setOther} nothingFoundMessage="No other document of this type" />
        {other && (
          <QueryState query={comparison}>
            {(c) => (
              <>
                <WideTable>
                  <Table.Thead>
                    <Table.Tr>
                      <Table.Th>Value</Table.Th>
                      <Table.Th>{c.left.name}</Table.Th>
                      <Table.Th>{c.right.name}</Table.Th>
                    </Table.Tr>
                  </Table.Thead>
                  <Table.Tbody>
                    {c.fields.map((f) => (
                      <Table.Tr key={f.name} bg={f.same ? undefined : 'var(--mantine-color-yellow-light)'}>
                        <Table.Td>{f.name}</Table.Td>
                        <Table.Td>{shown(f.left)}</Table.Td>
                        <Table.Td>{shown(f.right)}</Table.Td>
                      </Table.Tr>
                    ))}
                  </Table.Tbody>
                </WideTable>
                <Text size="sm" fw={600}>
                  Lines that differ
                </Text>
                {c.lines.length === 0 && <Text size="sm">None.</Text>}
                {c.lines.map((l, i) => (
                  <Text key={i} size="xs" ff="monospace" c={l.side === 'LEFT' ? 'red' : 'green'}>
                    {l.side === 'LEFT' ? '−' : '+'} {l.text}
                  </Text>
                ))}
                {c.more && <Text size="xs">Only the first part of the differences is shown.</Text>}
              </>
            )}
          </QueryState>
        )}
      </Stack>
    </Modal>
  )
}

function Reading({ reading: r }: { reading: DocumentReading }) {
  const kind = r.data.definition
  const label = (name: string) => [...kind.fields, ...kind.tables].find((f) => f.name === name)?.label ?? name
  return (
    <Card withBorder padding="md">
      <Group justify="space-between" mb="xs">
        <Group gap="xs">
          <Text fw={600}>{r.source === 'MACHINE' ? 'Read by the machine' : `Checked by ${r.createdBy}`}</Text>
          {r.decision && <StatusBadge value={r.decision} />}
        </Group>
        <Text size="xs" c="dimmed">
          {formatDateTime(r.createdAt)} · {r.typeKey} version {r.typeVersion}
        </Text>
      </Group>
      <Stack>
        {r.comment && (
          <Alert color="gray" variant="light">
            {r.comment}
          </Alert>
        )}
        <Problems problems={r.problems} />
        {r.changes.length > 0 && (
          <WideTable withTableBorder>
            <Table.Thead>
              <Table.Tr>
                <Table.Th>Corrected</Table.Th>
                <Table.Th>From</Table.Th>
                <Table.Th>To</Table.Th>
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {r.changes.map((c) => (
                <Table.Tr key={c.field}>
                  <Table.Td>{label(c.field)}</Table.Td>
                  <Table.Td>{Array.isArray(c.from) ? `${c.from.length} rows` : shown(c.from)}</Table.Td>
                  <Table.Td>{Array.isArray(c.to) ? `${c.to.length} rows` : shown(c.to)}</Table.Td>
                </Table.Tr>
              ))}
            </Table.Tbody>
          </WideTable>
        )}
        <ReadingValues kind={kind} fields={r.data.fields} tables={r.data.tables} />
      </Stack>
    </Card>
  )
}

export function DocumentPage() {
  const tenantId = useTenantId()
  const { documentId = '' } = useParams()
  const api = useApi()
  const navigate = useNavigate()
  const { permissions } = useAccess(tenantId)
  const [comparing, setComparing] = useState(false)
  const [processing, setProcessing] = useState(false)
  const detail = useQuery({
    queryKey: ['tenant', tenantId, 'documents', documentId],
    queryFn: () => api.get<DocumentDetail>(tenantApi(tenantId, `/documents/${documentId}`)),
    refetchInterval: 5000,
  })
  const download = useActionMutation({ action: (d: StoredDocument) => api.download(tenantApi(tenantId, `/documents/${d.id}/file`), d.name), invalidate: [] })
  const remove = useActionMutation({
    action: (d: StoredDocument) => api.del(tenantApi(tenantId, `/documents/${d.id}`)),
    invalidate: [['tenant', tenantId, 'documents']],
    successMessage: 'Document deleted',
    onSuccess: () => navigate(`/t/${tenantId}/documents`),
  })
  if (detail.error) return <Alert color="red">{errorMessage(detail.error)}</Alert>
  return (
    <QueryState query={detail} page="Document">
      {({ document: d, readings }) => (
        <>
          <Breadcrumbs mb="sm">
            <Anchor component={Link} to={`/t/${tenantId}/documents`} size="sm">
              Documents
            </Anchor>
            <Text size="sm">{d.name}</Text>
          </Breadcrumbs>
          <PageHeader
            title={d.name}
            actions={
              <>
                <StatusBadge value={d.status} />
                <Button variant="default" onClick={() => download.mutate(d)} loading={download.isPending}>
                  Download original
                </Button>
                {permissions.can('execution:run', d.workspaceId) && <Button onClick={() => setProcessing(true)}>Process</Button>}
                <Button variant="default" onClick={() => setComparing(true)} disabled={readings.length === 0}>
                  Compare
                </Button>
                {permissions.can('document:manage', d.workspaceId) && (
                  <Button color="red" variant="light" loading={remove.isPending} onClick={() => window.confirm(`Delete ${d.name} with everything that was read from it? This cannot be undone.`) && remove.mutate(d)}>
                    Delete
                  </Button>
                )}
              </>
            }
          />
          <Stack>
            <Card withBorder padding="md">
              <Text size="sm">
                Added {formatDateTime(d.createdAt)} by {d.createdBy === 'engine' ? 'an automation' : d.createdBy}
                {d.executionId && (
                  <>
                    {' · '}
                    <Anchor component={Link} to={`/t/${tenantId}/executions/${d.executionId}`} inherit>
                      last processed in this execution
                    </Anchor>
                  </>
                )}
              </Text>
              <Text size="xs" c="dimmed" style={{ wordBreak: 'break-all' }}>
                {d.mediaType} · {d.sizeBytes} bytes · SHA-256 {d.sha256}
              </Text>
            </Card>
            {readings.length === 0 ? <EmptyState>Nothing has been read from this document yet.</EmptyState> : <Badge variant="light">History, newest first</Badge>}
            {readings.map((r) => (
              <Reading key={r.number} reading={r} />
            ))}
          </Stack>
          <Compare document={comparing ? d : null} onClose={() => setComparing(false)} />
          {processing && <ProcessModal tenantId={tenantId} document={d} onClose={() => setProcessing(false)} />}
        </>
      )}
    </QueryState>
  )
}
