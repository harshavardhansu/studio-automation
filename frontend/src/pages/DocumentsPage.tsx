import { Anchor, Button, FileInput, Group, Modal, Select, Stack, Table, Tabs, Text } from '@mantine/core'
import { notifications } from '@mantine/notifications'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { Link, useNavigate } from 'react-router'
import { errorMessage, useApi } from '../api/client'
import { tenantApi, useAccess, useTenantId } from '../api/hooks'
import type { DocumentType, Page, StoredDocument, Workspace } from '../api/types'
import { EmptyState, PageHeader, QueryState, StatusBadge, WideTable } from '../components/common'
import { formatDateTime, many, useActionMutation } from '../components/helpers'
import { ProcessingFields } from '../components/ProcessDocument'
import { useProcessing } from '../components/processing'
import { DocumentTypes } from './DocumentTypes'

const STATUSES = ['NEW', 'NEEDS_REVIEW', 'ACCEPTED', 'REJECTED', 'UNRELIABLE']

function UploadModal({ opened, onClose }: { opened: boolean; onClose: () => void }) {
  const tenantId = useTenantId()
  const api = useApi()
  const navigate = useNavigate()
  const { permissions } = useAccess(tenantId)
  const [file, setFile] = useState<File | null>(null)
  const [chosen, setChosen] = useState<string | null>(null)
  const workspaces = useQuery({
    queryKey: ['tenant', tenantId, 'workspaces'],
    queryFn: () => api.get<Workspace[]>(tenantApi(tenantId, '/workspaces')),
    enabled: opened,
  })
  const usable = (workspaces.data ?? []).filter((w) => w.status === 'ACTIVE' && permissions.can('document:manage', w.id))
  const workspaceId = chosen ?? (usable.length === 1 ? usable[0].id : null)
  const processing = useProcessing(tenantId, opened ? workspaceId : null)
  const upload = useActionMutation({
    action: async (added: File) => {
      const query = new URLSearchParams({ workspaceId: workspaceId!, name: added.name })
      const document = await api.upload<StoredDocument>(tenantApi(tenantId, `/documents?${query}`), added)
      if (!processing.automationId) return { document, started: null, problem: null }
      // From here on the document is there. Adding it again would not help.
      return processing.start(document.id).then(
        (started) => ({ document, started, problem: null }),
        (error: unknown) => ({ document, started: null, problem: errorMessage(error) }),
      )
    },
    invalidate: [['tenant', tenantId, 'documents']],
    successMessage: ({ document, started }) => (started ? `Added ${document.name} and started the automation` : `Added ${document.name}`),
    onSuccess: ({ document, started, problem }) => {
      if (problem) notifications.show({ color: 'red', title: 'The automation did not start', message: problem, autoClose: 8000 })
      onClose()
      navigate(started ? `/t/${tenantId}/executions/${started.id}` : `/t/${tenantId}/documents/${document.id}`)
    },
  })
  return (
    <Modal opened={opened} onClose={onClose} title="Add a document">
      <Stack>
        <FileInput label="File" description="PDF, PNG, JPEG or TIFF; at most 20 MB and 30 pages." placeholder="Choose a file" required value={file} onChange={setFile} accept=".pdf,.png,.jpg,.jpeg,.tif,.tiff" />
        <Select
          label="Workspace"
          required
          description="Its members with access to documents can see the file."
          data={usable.map((w) => ({ value: w.id, label: w.name }))}
          value={workspaceId}
          onChange={(v) => {
            setChosen(v)
            processing.setAutomationId(null)
          }}
          allowDeselect={false}
        />
        <ProcessingFields state={processing} optional />
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button disabled={!file || !workspaceId || (processing.automationId !== null && !processing.ready)} loading={upload.isPending} onClick={() => file && upload.mutate(file)}>
            {processing.automationId ? 'Add and process' : 'Add'}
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
              <WideTable minWidth={760} striped highlightOnHover>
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
              </WideTable>
              <Group justify="space-between">
                <Text size="sm" c="dimmed">
                  {many(found.totalItems, 'document')}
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
