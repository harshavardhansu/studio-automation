import { Anchor, Button, FileInput, Group, Modal, Select, Stack, Table, Tabs, Text } from '@mantine/core'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { Link, useNavigate } from 'react-router'
import { useApi } from '../api/client'
import { tenantApi, useAccess, useTenantId } from '../api/hooks'
import type { Automation, AutomationVersion, DocumentType, Execution, Page, StoredDocument, Workspace } from '../api/types'
import { EmptyState, PageHeader, QueryState, StatusBadge } from '../components/common'
import { formatDateTime, useActionMutation } from '../components/helpers'
import type { VersionDetail } from '../studio/types'
import { DocumentTypes } from './DocumentTypes'

const STATUSES = ['NEW', 'NEEDS_REVIEW', 'ACCEPTED', 'REJECTED', 'UNRELIABLE']

function UploadModal({ opened, onClose }: { opened: boolean; onClose: () => void }) {
  const tenantId = useTenantId()
  const api = useApi()
  const navigate = useNavigate()
  const { permissions } = useAccess(tenantId)
  const [file, setFile] = useState<File | null>(null)
  const [workspaceId, setWorkspaceId] = useState<string | null>(null)
  const [automationId, setAutomationId] = useState<string | null>(null)
  const workspaces = useQuery({
    queryKey: ['tenant', tenantId, 'workspaces'],
    queryFn: () => api.get<Workspace[]>(tenantApi(tenantId, '/workspaces')),
    enabled: opened,
  })
  const automations = useQuery({
    queryKey: ['tenant', tenantId, 'automations', 'picker'],
    queryFn: () => api.get<Page<Automation>>(tenantApi(tenantId, '/automations?size=200')),
    enabled: opened,
  })
  // The automation gets the document's id in its IN argument "document".
  const accepts = useQuery({
    queryKey: ['tenant', tenantId, 'automations', automationId, 'takes-document'],
    queryFn: async () => {
      const versions = await api.get<AutomationVersion[]>(tenantApi(tenantId, `/automations/${automationId}/versions`))
      const latest = versions.filter((v) => v.status === 'PUBLISHED').sort((a, b) => b.versionNumber - a.versionNumber)[0]
      if (!latest) return false
      const detail = await api.get<VersionDetail>(tenantApi(tenantId, `/automations/${automationId}/versions/${latest.id}`))
      return (detail.definition?.arguments ?? []).some((a) => a.direction === 'IN' && a.name === 'document')
    },
    enabled: opened && !!automationId,
  })
  const upload = useActionMutation({
    action: async (chosen: File) => {
      const query = new URLSearchParams({ workspaceId: workspaceId!, name: chosen.name })
      const document = await api.upload<StoredDocument>(tenantApi(tenantId, `/documents?${query}`), chosen)
      const started = automationId
        ? await api.post<Execution>(tenantApi(tenantId, '/executions'), { automationId, inputs: { document: document.id } })
        : null
      return { document, started }
    },
    invalidate: [['tenant', tenantId, 'documents']],
    successMessage: ({ document, started }) => (started ? `Added ${document.name} and started the automation` : `Added ${document.name}`),
    onSuccess: ({ document, started }) => {
      onClose()
      navigate(started ? `/t/${tenantId}/executions/${started.id}` : `/t/${tenantId}/documents/${document.id}`)
    },
  })
  const usable = (workspaces.data ?? []).filter((w) => w.status === 'ACTIVE' && permissions.can('document:manage', w.id))
  const wrong = automationId !== null && accepts.data === false
  return (
    <Modal opened={opened} onClose={onClose} title="Add a document">
      <Stack>
        <FileInput label="File" description="PDF, PNG, JPEG or TIFF; at most 20 MB and 30 pages." required value={file} onChange={setFile} accept=".pdf,.png,.jpg,.jpeg,.tif,.tiff" />
        <Select
          label="Workspace"
          required
          description="Its members with access to documents can see the file."
          data={usable.map((w) => ({ value: w.id, label: w.name }))}
          value={workspaceId}
          onChange={(v) => {
            setWorkspaceId(v)
            setAutomationId(null)
          }}
        />
        <Select
          label="Process it with"
          description="Starts the newest version of an automation that has an IN argument named document."
          placeholder="Only add it"
          clearable
          searchable
          disabled={!workspaceId}
          data={(automations.data?.items ?? [])
            .filter((a) => a.workspaceId === workspaceId && a.status === 'ACTIVE' && a.latestVersion !== null)
            .map((a) => ({ value: a.id, label: a.name }))}
          value={automationId}
          onChange={setAutomationId}
          error={wrong ? 'The newest published version has no IN argument named document.' : undefined}
        />
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button disabled={!file || !workspaceId || wrong || (automationId !== null && accepts.isPending)} loading={upload.isPending} onClick={() => file && upload.mutate(file)}>
            {automationId ? 'Add and process' : 'Add'}
          </Button>
        </Group>
      </Stack>
    </Modal>
  )
}

function DocumentList() {
  const tenantId = useTenantId()
  const api = useApi()
  const [status, setStatus] = useState<string | null>(null)
  const [typeKey, setTypeKey] = useState<string | null>(null)
  const [page, setPage] = useState(0)
  const types = useQuery({
    queryKey: ['tenant', tenantId, 'document-types'],
    queryFn: () => api.get<DocumentType[]>(tenantApi(tenantId, '/document-types')),
  })
  const query = new URLSearchParams({ page: String(page), size: '50', ...(status ? { status } : {}), ...(typeKey ? { typeKey } : {}) })
  const documents = useQuery({
    queryKey: ['tenant', tenantId, 'documents', status, typeKey, page],
    queryFn: () => api.get<Page<StoredDocument>>(tenantApi(tenantId, `/documents?${query}`)),
    refetchInterval: 5000,
  })
  const typeName = (key: string | null) => types.data?.find((t) => t.key === key)?.name ?? key ?? '—'
  return (
    <Stack>
      <Group>
        <Select placeholder="Any status" aria-label="Status" clearable data={STATUSES.map((s) => ({ value: s, label: s.replaceAll('_', ' ').toLowerCase() }))} value={status} onChange={(v) => { setStatus(v); setPage(0) }} />
        <Select placeholder="Any type" aria-label="Document type" clearable data={(types.data ?? []).map((t) => ({ value: t.key, label: t.name }))} value={typeKey} onChange={(v) => { setTypeKey(v); setPage(0) }} />
      </Group>
      <QueryState query={documents}>
        {(found) =>
          found.items.length === 0 ? (
            <EmptyState>No documents here yet.</EmptyState>
          ) : (
            <>
              <Table.ScrollContainer minWidth={760}>
                <Table striped highlightOnHover>
                  <Table.Thead>
                    <Table.Tr>
                      <Table.Th>Name</Table.Th>
                      <Table.Th>Type</Table.Th>
                      <Table.Th>Status</Table.Th>
                      <Table.Th>Added</Table.Th>
                      <Table.Th>Size</Table.Th>
                    </Table.Tr>
                  </Table.Thead>
                  <Table.Tbody>
                    {found.items.map((d) => (
                      <Table.Tr key={d.id}>
                        <Table.Td>
                          <Anchor component={Link} to={`/t/${tenantId}/documents/${d.id}`} size="sm">
                            {d.name}
                          </Anchor>
                        </Table.Td>
                        <Table.Td>
                          <Text size="sm">{typeName(d.typeKey)}</Text>
                        </Table.Td>
                        <Table.Td>
                          <StatusBadge value={d.status} />
                        </Table.Td>
                        <Table.Td>
                          <Text size="sm">{formatDateTime(d.createdAt)}</Text>
                          <Text size="xs" c="dimmed">
                            {d.createdBy === 'engine' ? 'by an automation' : d.createdBy}
                          </Text>
                        </Table.Td>
                        <Table.Td>
                          <Text size="sm">{Math.max(1, Math.round(d.sizeBytes / 1024))} KB</Text>
                        </Table.Td>
                      </Table.Tr>
                    ))}
                  </Table.Tbody>
                </Table>
              </Table.ScrollContainer>
              <Group justify="space-between">
                <Text size="sm" c="dimmed">
                  {found.totalItems} document(s)
                </Text>
                <Group gap="xs">
                  <Button size="xs" variant="default" disabled={page === 0} onClick={() => setPage(page - 1)}>
                    Newer
                  </Button>
                  <Button size="xs" variant="default" disabled={(page + 1) * found.size >= found.totalItems} onClick={() => setPage(page + 1)}>
                    Older
                  </Button>
                </Group>
              </Group>
            </>
          )
        }
      </QueryState>
    </Stack>
  )
}

export function DocumentsPage() {
  const tenantId = useTenantId()
  const { permissions } = useAccess(tenantId)
  const [adding, setAdding] = useState(false)
  const [tab, setTab] = useState<string | null>(null)
  const canRead = permissions.canAnywhere('document:read')
  return (
    <>
      <PageHeader
        title="Documents"
        description="Files that automations read. What was found, how sure it is and who corrected it stays with the document."
        actions={permissions.canAnywhere('document:manage') && <Button onClick={() => setAdding(true)}>Add a document</Button>}
      />
      {/* Permissions arrive after the first drawing, so the first tab is chosen anew until somebody picks one. */}
      <Tabs value={tab ?? (canRead ? 'documents' : 'types')} onChange={setTab} keepMounted={false}>
        <Tabs.List mb="md">
          {canRead && <Tabs.Tab value="documents">Documents</Tabs.Tab>}
          <Tabs.Tab value="types">Document types</Tabs.Tab>
        </Tabs.List>
        <Tabs.Panel value="documents">
          <DocumentList />
        </Tabs.Panel>
        <Tabs.Panel value="types">
          <DocumentTypes />
        </Tabs.Panel>
      </Tabs>
      <UploadModal opened={adding} onClose={() => setAdding(false)} />
    </>
  )
}
