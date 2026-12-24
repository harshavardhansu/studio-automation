import { ActionIcon, Anchor, Breadcrumbs, Button, Card, Grid, Group, NumberInput, ScrollArea, Stack, Table, Text, Textarea, TextInput } from '@mantine/core'
import { IconPlus, IconTrash } from '@tabler/icons-react'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router'
import { useApi } from '../api/client'
import { tenantApi, useTenantId } from '../api/hooks'
import type { Approval, DocumentReview, FoundTable, FoundValue, TableRow, ValueType } from '../api/types'
import { EmptyState, PageHeader, QueryState } from '../components/common'
import { Confidence, PagePicture, Problems, type Mark } from '../components/documents'
import { shown, useActionMutation } from '../components/helpers'

type Value = string | number | null

function ValueInput({ type, value, onChange, label, onFocus, id }: { type: ValueType; value: Value; onChange: (v: Value) => void; label: string; onFocus?: () => void; id?: string }) {
  if (type === 'NUMBER') {
    return <NumberInput id={id} aria-label={label} value={typeof value === 'number' ? value : ''} onChange={(v) => onChange(typeof v === 'number' ? v : null)} onFocus={onFocus} hideControls />
  }
  return <TextInput id={id} aria-label={label} type={type === 'DATE' ? 'date' : 'text'} value={value === null ? '' : String(value)} onChange={(e) => onChange(e.currentTarget.value || null)} onFocus={onFocus} />
}

function ReviewForm({ tenantId, review }: { tenantId: string; review: DocumentReview }) {
  const api = useApi()
  const navigate = useNavigate()
  const reading = review.document.readings[0]
  const kind = reading.data.definition
  const [fields, setFields] = useState<Record<string, Value>>(() => Object.fromEntries(kind.fields.map((f) => [f.name, reading.data.fields[f.name]?.value ?? null])))
  const [tables, setTables] = useState<Record<string, TableRow[]>>(() => Object.fromEntries(kind.tables.map((t) => [t.name, reading.data.tables[t.name]?.rows ?? []])))
  const [comment, setComment] = useState('')
  const [active, setActive] = useState<string | null>(null)
  const decide = useActionMutation({
    action: (decision: 'ACCEPTED' | 'REJECTED') => api.post<Approval>(tenantApi(tenantId, `/reviews/${review.review.id}/decision`), { decision, fields, tables, comment }),
    invalidate: [['tenant', tenantId, 'approvals'], ['tenant', tenantId, 'documents'], ['tenant', tenantId, 'executions']],
    successMessage: 'Decision saved. The workflow goes on.',
    onSuccess: () => navigate(`/t/${tenantId}/approvals`),
  })
  const found = (name: string): FoundValue | undefined => reading.data.fields[name]
  const marks = (page: number): Mark[] =>
    kind.fields.flatMap((f) => {
      const v = found(f.name)
      return v?.box && v.page === page ? [{ name: f.name, box: v.box, doubtful: v.confidence < kind.acceptAt }] : []
    })
  const select = (name: string) => {
    setActive(name)
    document.getElementById(`field-${name}`)?.focus()
  }
  return (
    <Grid>
      <Grid.Col span={{ base: 12, lg: 7 }}>
        <ScrollArea h={{ base: 420, lg: 'calc(100dvh - 210px)' }} type="auto">
          <Stack>
            {review.pages.length === 0 && <EmptyState>There are no pictures of the pages.</EmptyState>}
            {review.pages.map((id, i) => (
              <PagePicture key={id} path={tenantApi(tenantId, `/reviews/${review.review.id}/pages/${id}`)} number={i + 1} marks={marks(i + 1)} active={active} onSelect={select} />
            ))}
          </Stack>
        </ScrollArea>
      </Grid.Col>
      <Grid.Col span={{ base: 12, lg: 5 }}>
        <ScrollArea h={{ base: undefined, lg: 'calc(100dvh - 210px)' }} type="auto">
          <Stack pr="sm">
            <Problems problems={reading.problems} />
            {kind.fields.map((f) => {
              const v = found(f.name)
              const expected = reading.data.reference[f.name]
              return (
                <div key={f.name}>
                  <Group justify="space-between" mb={2}>
                    <Text size="sm" fw={500}>
                      {f.label}
                      {f.required && ' *'}
                    </Text>
                    {v && <Confidence value={v} acceptAt={kind.acceptAt} />}
                  </Group>
                  <ValueInput id={`field-${f.name}`} type={f.type} label={f.label} value={fields[f.name]} onChange={(value) => setFields({ ...fields, [f.name]: value })} onFocus={() => setActive(f.name)} />
                  <Text size="xs" c="dimmed">
                    {v?.written && v.written !== String(v.value) ? `In the document: ${v.written}. ` : ''}
                    {expected !== undefined && expected !== null ? `Expected: ${shown(expected)}` : ''}
                  </Text>
                </div>
              )
            })}
            {kind.tables.map((t) => {
              const rows = tables[t.name]
              const set = (next: TableRow[]) => setTables({ ...tables, [t.name]: next })
              const original: FoundTable | undefined = reading.data.tables[t.name]
              return (
                <Card key={t.name} withBorder padding="xs">
                  <Group justify="space-between" mb={4}>
                    <Text size="sm" fw={500}>
                      {t.label}
                    </Text>
                    {original && <Confidence value={original} acceptAt={kind.acceptAt} />}
                  </Group>
                  <Table.ScrollContainer minWidth={t.columns.length * 110}>
                    <Table verticalSpacing={2} horizontalSpacing={4}>
                      <Table.Thead>
                        <Table.Tr>
                          {t.columns.map((c) => (
                            <Table.Th key={c.name}>{c.heading}</Table.Th>
                          ))}
                          <Table.Th />
                        </Table.Tr>
                      </Table.Thead>
                      <Table.Tbody>
                        {rows.map((row, i) => (
                          <Table.Tr key={i}>
                            {t.columns.map((c) => (
                              <Table.Td key={c.name}>
                                <ValueInput type={c.type} label={`${c.heading}, row ${i + 1}`} value={row[c.name] ?? null} onChange={(value) => set(rows.map((r, j) => (j === i ? { ...r, [c.name]: value } : r)))} />
                              </Table.Td>
                            ))}
                            <Table.Td>
                              <ActionIcon variant="subtle" color="red" aria-label={`Remove row ${i + 1}`} onClick={() => set(rows.filter((_, j) => j !== i))}>
                                <IconTrash size={14} />
                              </ActionIcon>
                            </Table.Td>
                          </Table.Tr>
                        ))}
                      </Table.Tbody>
                    </Table>
                  </Table.ScrollContainer>
                  <Button size="compact-xs" variant="light" leftSection={<IconPlus size={14} />} onClick={() => set([...rows, Object.fromEntries(t.columns.map((c) => [c.name, null]))])}>
                    Add row
                  </Button>
                </Card>
              )
            })}
            <Textarea label="Comment" description="Needed to reject, or to accept values that still break a rule." value={comment} onChange={(e) => setComment(e.currentTarget.value)} maxLength={4000} autosize minRows={2} />
            <Group justify="flex-end">
              <Button color="red" variant="light" loading={decide.isPending && decide.variables === 'REJECTED'} onClick={() => decide.mutate('REJECTED')}>
                Reject
              </Button>
              <Button color="green" loading={decide.isPending && decide.variables === 'ACCEPTED'} onClick={() => decide.mutate('ACCEPTED')}>
                Accept values
              </Button>
            </Group>
          </Stack>
        </ScrollArea>
      </Grid.Col>
    </Grid>
  )
}

export function ReviewPage() {
  const tenantId = useTenantId()
  const { reviewId = '' } = useParams()
  const api = useApi()
  const review = useQuery({
    queryKey: ['tenant', tenantId, 'reviews', reviewId],
    queryFn: () => api.get<DocumentReview>(tenantApi(tenantId, `/reviews/${reviewId}`)),
    refetchOnWindowFocus: false, // the reviewer's corrections must not be overwritten
  })
  return (
    <QueryState query={review}>
      {(r) => (
        <>
          <Breadcrumbs mb="sm">
            <Anchor component={Link} to={`/t/${tenantId}/approvals`} size="sm">
              Approvals
            </Anchor>
            <Text size="sm">{r.document.document.name}</Text>
          </Breadcrumbs>
          <PageHeader title={r.review.title} description={`${r.review.automationName} v${r.review.versionNumber} waits for this document. Click a value on the page, or go through the list.`} />
          {r.review.status === 'PENDING' ? <ReviewForm tenantId={tenantId} review={r} /> : <EmptyState>This document has been decided already.</EmptyState>}
        </>
      )}
    </QueryState>
  )
}
