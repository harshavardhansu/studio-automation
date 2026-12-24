import { Alert, Anchor, Badge, Button, Checkbox, Group, Modal, NumberInput, Progress, Stack, Table, Tabs, Text, TextInput, Title } from '@mantine/core'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { Link, useSearchParams } from 'react-router'
import { useApi } from '../api/client'
import type { AccessReview, AccessReviewDetail, Retention, RetentionRules } from '../api/governance'
import { tenantApi, useAccess, useTenantId } from '../api/hooks'
import { EmptyState, PageHeader, QueryState, StatusBadge } from '../components/common'
import { formatDateTime, useActionMutation } from '../components/helpers'

export function GovernancePage() {
  const tenantId = useTenantId()
  const { permissions } = useAccess(tenantId)
  const [params, setParams] = useSearchParams()
  const canManage = permissions.can('governance:manage')
  return (
    <>
      <PageHeader title="Governance" description="Who still needs which access, and how long details are kept." />
      <Tabs value={params.get('tab') ?? 'reviews'} onChange={(tab) => setParams(tab && tab !== 'reviews' ? { tab } : {}, { replace: true })} keepMounted={false}>
        <Tabs.List mb="md">
          <Tabs.Tab value="reviews">Access reviews</Tabs.Tab>
          <Tabs.Tab value="retention">Retention</Tabs.Tab>
        </Tabs.List>
        <Tabs.Panel value="reviews">
          <ReviewsTab tenantId={tenantId} canManage={canManage} open={params.get('review')} onOpen={(id) => setParams(id ? { review: id } : {})} />
        </Tabs.Panel>
        <Tabs.Panel value="retention">
          <RetentionTab tenantId={tenantId} canManage={canManage} />
        </Tabs.Panel>
      </Tabs>
    </>
  )
}

function inWeeks(weeks: number): string {
  return new Date(Date.now() + weeks * 7 * 86_400_000).toISOString().slice(0, 10)
}

function ReviewsTab({ tenantId, canManage, open, onOpen }: { tenantId: string; canManage: boolean; open: string | null; onOpen: (id: string | null) => void }) {
  const api = useApi()
  const [beginning, setBeginning] = useState(false)
  const [name, setName] = useState('')
  const [due, setDue] = useState(() => inWeeks(4))
  const reviews = useQuery({
    queryKey: ['tenant', tenantId, 'access-reviews'],
    queryFn: () => api.get<AccessReview[]>(tenantApi(tenantId, '/access-reviews')),
  })
  const begin = useActionMutation({
    action: () => api.post<AccessReviewDetail>(tenantApi(tenantId, '/access-reviews'), { name, dueAt: new Date(`${due}T23:59:59`).toISOString() }),
    invalidate: [['tenant', tenantId, 'access-reviews']],
    successMessage: 'Review started',
    onSuccess: (d) => {
      setBeginning(false)
      onOpen(d.review.id)
    },
  })
  if (open) return <Review tenantId={tenantId} reviewId={open} canManage={canManage} onBack={() => onOpen(null)} />
  return (
    <>
      <Group justify="space-between" mb="sm">
        <Text size="sm" c="dimmed">
          A review lists every role assignment. Somebody decides for each whether it is still needed.
        </Text>
        {canManage && <Button onClick={() => setBeginning(true)}>Start a review</Button>}
      </Group>
      <QueryState query={reviews}>
        {(items) =>
          items.length === 0 ? (
            <EmptyState>No reviews yet.</EmptyState>
          ) : (
            <Table striped>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Review</Table.Th>
                  <Table.Th>State</Table.Th>
                  <Table.Th>Decided</Table.Th>
                  <Table.Th>Due</Table.Th>
                  <Table.Th>Completed</Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {items.map((r) => (
                  <Table.Tr key={r.id}>
                    <Table.Td>
                      <Anchor component="button" size="sm" onClick={() => onOpen(r.id)}>
                        {r.name}
                      </Anchor>
                    </Table.Td>
                    <Table.Td>
                      <StatusBadge value={r.status} />
                    </Table.Td>
                    <Table.Td>
                      {r.items - r.undecided} of {r.items}
                    </Table.Td>
                    <Table.Td>
                      <Text size="sm" c={r.status === 'OPEN' && new Date(r.dueAt) < new Date() ? 'red' : undefined}>
                        {formatDateTime(r.dueAt)}
                      </Text>
                    </Table.Td>
                    <Table.Td>
                      <Text size="sm">{r.completedAt ? `${formatDateTime(r.completedAt)} by ${r.completedBy}` : '—'}</Text>
                    </Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          )
        }
      </QueryState>
      <Modal opened={beginning} onClose={() => setBeginning(false)} title="Start an access review">
        <Stack>
          <TextInput label="Name" placeholder="For example 4th quarter" required value={name} onChange={(e) => setName(e.currentTarget.value)} maxLength={100} data-autofocus />
          <TextInput type="date" label="Due" required value={due} onChange={(e) => setDue(e.currentTarget.value)} />
          <Group justify="flex-end">
            <Button variant="default" onClick={() => setBeginning(false)}>
              Cancel
            </Button>
            <Button disabled={!name.trim() || !due} loading={begin.isPending} onClick={() => begin.mutate(undefined)}>
              Start
            </Button>
          </Group>
        </Stack>
      </Modal>
    </>
  )
}

function Review({ tenantId, reviewId, canManage, onBack }: { tenantId: string; reviewId: string; canManage: boolean; onBack: () => void }) {
  const api = useApi()
  const [chosen, setChosen] = useState<string[]>([])
  const detail = useQuery({
    queryKey: ['tenant', tenantId, 'access-reviews', reviewId],
    queryFn: () => api.get<AccessReviewDetail>(tenantApi(tenantId, `/access-reviews/${reviewId}`)),
  })
  const invalidate = [['tenant', tenantId]]
  const path = (end: string) => tenantApi(tenantId, `/access-reviews/${reviewId}/${end}`)
  const decide = useActionMutation({
    action: (decision: 'KEEP' | 'REVOKE') => api.post<AccessReviewDetail>(path('decisions'), { itemIds: chosen, decision }),
    invalidate,
    onSuccess: () => setChosen([]),
  })
  const end = useActionMutation({
    action: (how: 'completion' | 'cancel') => api.post<AccessReviewDetail>(path(how)),
    invalidate,
    successMessage: (d) => (d.review.status === 'COMPLETED' ? 'Review completed' : 'Review cancelled'),
  })
  return (
    <QueryState query={detail}>
      {({ review: r, items }) => {
        const working = canManage && r.status === 'OPEN'
        const mine = items.filter((i) => !i.own).map((i) => i.id)
        return (
          <Stack>
            <Group justify="space-between">
              <div>
                <Anchor component="button" size="sm" onClick={onBack}>
                  All reviews
                </Anchor>
                <Title order={4}>
                  {r.name} <StatusBadge value={r.status} />
                </Title>
              </div>
              {working && (
                <Group>
                  <Button variant="default" disabled={chosen.length === 0} loading={decide.isPending && decide.variables === 'KEEP'} onClick={() => decide.mutate('KEEP')}>
                    Keep {chosen.length || ''}
                  </Button>
                  <Button color="red" variant="light" disabled={chosen.length === 0} loading={decide.isPending && decide.variables === 'REVOKE'} onClick={() => decide.mutate('REVOKE')}>
                    Remove {chosen.length || ''}
                  </Button>
                </Group>
              )}
            </Group>
            <div>
              <Progress value={r.items ? (100 * (r.items - r.undecided)) / r.items : 0} aria-label="Decided" />
              <Text size="xs" c="dimmed" mt={4}>
                {r.items - r.undecided} of {r.items} decided, {r.toRemove} to be removed. Due {formatDateTime(r.dueAt)}.
              </Text>
            </div>
            <Table.ScrollContainer minWidth={800}>
              <Table striped>
                <Table.Thead>
                  <Table.Tr>
                    {working && (
                      <Table.Th w={40}>
                        <Checkbox
                          aria-label="Choose all"
                          checked={mine.length > 0 && chosen.length === mine.length}
                          indeterminate={chosen.length > 0 && chosen.length < mine.length}
                          onChange={(e) => setChosen(e.currentTarget.checked ? mine : [])}
                        />
                      </Table.Th>
                    )}
                    <Table.Th>Member or group</Table.Th>
                    <Table.Th>Role</Table.Th>
                    <Table.Th>To consider</Table.Th>
                    <Table.Th>Decision</Table.Th>
                  </Table.Tr>
                </Table.Thead>
                <Table.Tbody>
                  {items.map((i) => (
                    <Table.Tr key={i.id}>
                      {working && (
                        <Table.Td>
                          <Checkbox
                            aria-label={`Choose ${i.subject}, ${i.roleName}`}
                            disabled={i.own}
                            checked={chosen.includes(i.id)}
                            onChange={(e) => setChosen(e.currentTarget.checked ? [...chosen, i.id] : chosen.filter((c) => c !== i.id))}
                          />
                        </Table.Td>
                      )}
                      <Table.Td>
                        <Text size="sm">{i.subject}</Text>
                        <Text size="xs" c="dimmed">
                          {i.isGroup ? `group, ${i.memberCount} member(s)` : `last sign-in ${formatDateTime(i.lastSignInAt)}`}
                        </Text>
                      </Table.Td>
                      <Table.Td>
                        <Text size="sm">{i.roleName}</Text>
                        <Text size="xs" c="dimmed">
                          {i.workspaceName ?? 'whole tenant'}
                        </Text>
                      </Table.Td>
                      <Table.Td>
                        {i.hints.map((h) => (
                          <Text key={h} size="xs">
                            {h}
                          </Text>
                        ))}
                        {i.own && (
                          <Text size="xs" c="orange">
                            Your own access: somebody else decides.
                          </Text>
                        )}
                      </Table.Td>
                      <Table.Td>
                        {i.decision ? (
                          <>
                            <Badge variant="light" color={i.decision === 'KEEP' ? 'green' : 'red'}>
                              {i.result ?? (i.decision === 'KEEP' ? 'keep' : 'remove')}
                            </Badge>
                            <Text size="xs" c="dimmed">
                              {i.decidedBy}
                            </Text>
                          </>
                        ) : (
                          <Text size="sm" c="dimmed">
                            open
                          </Text>
                        )}
                      </Table.Td>
                    </Table.Tr>
                  ))}
                </Table.Tbody>
              </Table>
            </Table.ScrollContainer>
            {working && (
              <Group justify="flex-end">
                <Button variant="subtle" color="gray" onClick={() => end.mutate('cancel')}>
                  Cancel the review
                </Button>
                <Button disabled={r.undecided > 0} loading={end.isPending} onClick={() => end.mutate('completion')}>
                  Complete and remove {r.toRemove}
                </Button>
              </Group>
            )}
          </Stack>
        )
      }}
    </QueryState>
  )
}

const KINDS: { key: Exclude<keyof RetentionRules, 'version'>; label: string; help: string }[] = [
  { key: 'evidenceDays', label: 'Pictures and logs of workers', help: 'Days after the execution ended' },
  { key: 'executionDays', label: 'Details of executions', help: 'Inputs, results, steps, logs, contents of queue items. What ran when, its result and who started it stay.' },
  { key: 'documentDays', label: 'Documents', help: 'The file and what was read from it' },
  { key: 'notificationDays', label: 'Notifications', help: 'Messages to members' },
]

function RetentionTab({ tenantId, canManage }: { tenantId: string; canManage: boolean }) {
  const api = useApi()
  const retention = useQuery({ queryKey: ['tenant', tenantId, 'retention'], queryFn: () => api.get<Retention>(tenantApi(tenantId, '/retention')) })
  return <QueryState query={retention}>{(r) => <RetentionForm key={r.rules.version} tenantId={tenantId} retention={r} canManage={canManage} />}</QueryState>
}

function RetentionForm({ tenantId, retention, canManage }: { tenantId: string; retention: Retention; canManage: boolean }) {
  const api = useApi()
  const [rules, setRules] = useState(retention.rules)
  const save = useActionMutation({
    action: () => api.put<Retention>(tenantApi(tenantId, '/retention'), rules),
    invalidate: [['tenant', tenantId, 'retention']],
    successMessage: 'Rules saved. They apply every night.',
  })
  const shorter = KINDS.some(({ key }) => rules[key] !== null && (retention.rules[key] === null || rules[key]! < retention.rules[key]!))
  return (
    <Stack gap="lg" maw={900}>
      <Stack gap="sm">
        {KINDS.map(({ key, label, help }) => (
          <NumberInput
            key={key}
            label={label}
            description={help}
            placeholder="Keep forever"
            suffix=" days"
            min={30}
            max={3650}
            value={rules[key] ?? ''}
            onChange={(v) => setRules({ ...rules, [key]: v === '' ? null : Number(v) })}
            disabled={!canManage}
            maw={420}
          />
        ))}
        <Text size="sm" c="dimmed">
          The audit history is never deleted. The last 30 days are always kept.
        </Text>
        {canManage && shorter && <Alert color="orange">Older details are deleted for good in the coming night. They cannot be brought back, except from a backup.</Alert>}
        {canManage && (
          <Group>
            <Button loading={save.isPending} onClick={() => save.mutate(undefined)}>
              Save rules
            </Button>
          </Group>
        )}
      </Stack>
      <div>
        <Title order={4} mb="xs">
          On hold
        </Title>
        {retention.holds.length === 0 ? (
          <Text size="sm" c="dimmed">
            Nothing. An execution can be put on hold on its page, for example for an investigation. Its details are then kept.
          </Text>
        ) : (
          <Table>
            <Table.Tbody>
              {retention.holds.map((h) => (
                <Table.Tr key={h.executionId}>
                  <Table.Td>
                    <Anchor component={Link} to={`/t/${tenantId}/executions/${h.executionId}`} size="sm">
                      {h.automationName}, {formatDateTime(h.createdAt)}
                    </Anchor>
                  </Table.Td>
                  <Table.Td>{h.reason}</Table.Td>
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
        )}
      </div>
      <div>
        <Title order={4} mb="xs">
          Deleted so far
        </Title>
        {retention.runs.length === 0 ? (
          <Text size="sm" c="dimmed">
            Nothing yet.
          </Text>
        ) : (
          <Table>
            <Table.Tbody>
              {retention.runs.map((r) => (
                <Table.Tr key={r.finishedAt}>
                  <Table.Td>{formatDateTime(r.finishedAt)}</Table.Td>
                  <Table.Td>
                    {Object.entries(r.deleted)
                      .map(([what, n]) => `${n} ${what}`)
                      .join(', ')}
                  </Table.Td>
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
        )}
      </div>
    </Stack>
  )
}
