import { Alert, Anchor, Badge, Button, Group, Modal, Select, Stack, Switch, Table, Text, Textarea, Timeline, Title } from '@mantine/core'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { Link } from 'react-router'
import { useApi } from '../api/client'
import type { Release, ReleaseAction, ReleaseDetail } from '../api/governance'
import { tenantApi } from '../api/hooks'
import type { AutomationVersion, Environment, Page } from '../api/types'
import { EmptyState, QueryState } from './common'
import { formatDateTime, useActionMutation } from './helpers'

const look: Record<Release['status'], [string, string]> = {
  REQUESTED: ['yellow', 'waits for approval'],
  ACTIVE: ['green', 'released'],
  REPLACED: ['gray', 'replaced'],
  REJECTED: ['red', 'rejected'],
  CANCELLED: ['gray', 'cancelled'],
  WITHDRAWN: ['orange', 'withdrawn'],
}

export function ReleaseBadge({ status }: { status: Release['status'] }) {
  const [color, text] = look[status]
  return (
    <Badge color={color} variant="light">
      {text}
    </Badge>
  )
}

/** Asks for the release of a version into an environment. */
export function RequestReleaseModal({
  tenantId,
  automationId,
  automationName,
  version,
  onClose,
}: {
  tenantId: string
  automationId: string
  automationName: string
  version: number
  onClose: (created?: Release) => void
}) {
  const api = useApi()
  const [environmentId, setEnvironmentId] = useState<string | null>(null)
  const [notes, setNotes] = useState('')
  const [moveTriggers, setMoveTriggers] = useState(true)
  const environments = useQuery({
    queryKey: ['tenant', tenantId, 'environments'],
    queryFn: () => api.get<Environment[]>(tenantApi(tenantId, '/environments')),
  })
  const active = (environments.data ?? []).filter((e) => e.status === 'ACTIVE')
  const chosen = active.find((e) => e.id === environmentId)
  const request = useActionMutation({
    action: () => api.post<Release>(tenantApi(tenantId, '/releases'), { automationId, versionNumber: version, environmentId, notes, moveTriggers }),
    invalidate: [['tenant', tenantId]],
    successMessage: (r) => (r.status === 'ACTIVE' ? 'Released' : 'Release requested. The approvers were notified.'),
    onSuccess: (r) => onClose(r),
  })
  return (
    <Modal opened onClose={() => onClose()} title={`Release ${automationName} v${version}`}>
      <Stack>
        <Select
          label="Environment"
          data={active.map((e) => ({ value: e.id, label: e.name }))}
          value={environmentId}
          onChange={setEnvironmentId}
          allowDeselect={false}
          required
        />
        {chosen && (
          <Text size="sm" c="dimmed">
            {chosen.releaseRequired
              ? `${chosen.approvalsRequired} approval(s) needed, from somebody other than you and the person who published this version.`
              : 'This environment needs no approval, so the release takes effect at once.'}
          </Text>
        )}
        <Textarea label="What changes, and how was it tested?" value={notes} onChange={(e) => setNotes(e.currentTarget.value)} maxLength={2000} autosize minRows={3} />
        <Switch
          label="Triggers and queues use this version from then on"
          description="Those of this automation in this environment. A rollback changes them back."
          checked={moveTriggers}
          onChange={(e) => setMoveTriggers(e.currentTarget.checked)}
        />
        <Group justify="flex-end">
          <Button variant="default" onClick={() => onClose()}>
            Cancel
          </Button>
          <Button disabled={!environmentId} loading={request.isPending} onClick={() => request.mutate(undefined)}>
            {chosen && !chosen.releaseRequired ? 'Release' : 'Ask for release'}
          </Button>
        </Group>
      </Stack>
    </Modal>
  )
}

/** What the last action led to. */
const outcomes: Record<Release['status'], string> = {
  REQUESTED: 'Your approval counts. More approvals are needed.',
  ACTIVE: 'Released',
  REPLACED: 'Replaced',
  REJECTED: 'Release rejected',
  CANCELLED: 'Request cancelled',
  WITHDRAWN: 'Release withdrawn',
}

const words: Record<ReleaseAction, string> = {
  APPROVE: 'Approve',
  REJECT: 'Reject',
  CANCEL: 'Cancel request',
  WITHDRAW: 'Withdraw',
  ROLL_BACK: 'Roll back',
}

/** A release with its history, and what the current member may do with it. */
export function ReleaseModal({ tenantId, releaseId, onClose }: { tenantId: string; releaseId: string; onClose: () => void }) {
  const api = useApi()
  const [comment, setComment] = useState('')
  const [asking, setAsking] = useState<ReleaseAction | null>(null)
  const detail = useQuery({
    queryKey: ['tenant', tenantId, 'releases', releaseId],
    queryFn: () => api.get<ReleaseDetail>(tenantApi(tenantId, `/releases/${releaseId}`)),
  })
  const act = useActionMutation({
    action: (action: ReleaseAction) => {
      const path = (end: string) => tenantApi(tenantId, `/releases/${releaseId}/${end}`)
      if (action === 'CANCEL') return api.post<Release>(path('cancel'))
      if (action === 'WITHDRAW' || action === 'ROLL_BACK') return api.post<Release>(path('withdrawal'), { reason: comment, rollBack: action === 'ROLL_BACK' })
      return api.post<Release>(path('decision'), { approved: action === 'APPROVE', comment })
    },
    invalidate: [['tenant', tenantId]],
    successMessage: (r) => outcomes[r.status],
    onSuccess: () => {
      setAsking(null)
      setComment('')
    },
  })
  return (
    <Modal opened onClose={onClose} title="Release" size="lg">
      <QueryState query={detail}>
        {({ release: r, includes, approvers }) => {
          const needsReason = asking === 'REJECT' || asking === 'WITHDRAW' || asking === 'ROLL_BACK'
          return (
            <Stack>
              <Group justify="space-between" align="flex-start">
                <div>
                  <Title order={4}>
                    <Anchor component={Link} to={`/t/${tenantId}/automations/${r.automationId}`} inherit>
                      {r.automationName}
                    </Anchor>{' '}
                    v{r.versionNumber}
                  </Title>
                  <Text size="sm" c="dimmed">
                    for {r.environmentName}
                  </Text>
                </div>
                <ReleaseBadge status={r.status} />
              </Group>
              {r.notes && (
                <Text size="sm" style={{ whiteSpace: 'pre-wrap' }}>
                  {r.notes}
                </Text>
              )}
              {r.changeNotes && (
                <Text size="sm">
                  <Text span c="dimmed" size="sm">
                    Notes of the version:{' '}
                  </Text>
                  {r.changeNotes}
                </Text>
              )}
              {includes.length > 0 && (
                <Text size="sm">
                  <Text span c="dimmed" size="sm">
                    Also covers the workflows it calls:{' '}
                  </Text>
                  {includes.map((i) => `${i.name} v${i.versionNumber}`).join(', ')}
                </Text>
              )}
              {r.status === 'REQUESTED' && (
                <Alert color={approvers.length ? 'blue' : 'orange'}>
                  {r.decisions.filter((d) => d.approved).length} of {r.approvalsRequired} approval(s) given.{' '}
                  {approvers.length ? `May approve: ${approvers.join(', ')}.` : 'Nobody else may approve it. Give another member a role with the permission release:approve.'}
                </Alert>
              )}
              {r.moved.length > 0 && (
                <Text size="sm">
                  <Text span c="dimmed" size="sm">
                    Changed to this version:{' '}
                  </Text>
                  {r.moved.map((m) => `${m.kind} ${m.name} (was v${m.fromVersion})`).join(', ')}
                </Text>
              )}
              <Timeline bulletSize={12} lineWidth={2}>
                <Timeline.Item title={`Asked for by ${r.requestedBy}`}>
                  <Text size="xs" c="dimmed">
                    {formatDateTime(r.requestedAt)} · version published by {r.publishedBy}
                  </Text>
                </Timeline.Item>
                {r.decisions.map((d) => (
                  <Timeline.Item key={d.user} title={`${d.approved ? 'Approved' : 'Rejected'} by ${d.user}`} color={d.approved ? 'green' : 'red'}>
                    {d.comment && <Text size="sm">{d.comment}</Text>}
                    <Text size="xs" c="dimmed">
                      {formatDateTime(d.decidedAt)}
                    </Text>
                  </Timeline.Item>
                ))}
                {r.activatedAt && (
                  <Timeline.Item title={`Released${r.replacesVersion ? `, in place of v${r.replacesVersion}` : ''}`} color="green">
                    <Text size="xs" c="dimmed">
                      {formatDateTime(r.activatedAt)}
                    </Text>
                  </Timeline.Item>
                )}
                {r.endedAt && r.status !== 'REJECTED' && (
                  <Timeline.Item title={`${r.status === 'REPLACED' ? 'Replaced' : r.status === 'CANCELLED' ? 'Cancelled' : 'Withdrawn'} by ${r.endedBy ?? '—'}`}>
                    {r.endReason && <Text size="sm">{r.endReason}</Text>}
                    <Text size="xs" c="dimmed">
                      {formatDateTime(r.endedAt)}
                    </Text>
                  </Timeline.Item>
                )}
              </Timeline>
              {asking ? (
                <Stack gap="sm">
                  {asking === 'ROLL_BACK' && <Text size="sm">Version {r.replacesVersion} runs again at once, without a new approval.</Text>}
                  {asking === 'WITHDRAW' && <Text size="sm">Then no version of this automation may run in {r.environmentName}. Running executions continue.</Text>}
                  <Textarea
                    label={needsReason ? 'Reason' : 'Comment'}
                    required={needsReason}
                    value={comment}
                    maxLength={needsReason && asking !== 'REJECT' ? 500 : 1000}
                    onChange={(e) => setComment(e.currentTarget.value)}
                    autosize
                    minRows={2}
                    data-autofocus
                  />
                  <Group justify="flex-end">
                    <Button variant="default" onClick={() => setAsking(null)}>
                      Back
                    </Button>
                    <Button
                      color={asking === 'APPROVE' ? undefined : 'red'}
                      disabled={needsReason && !comment.trim()}
                      loading={act.isPending}
                      onClick={() => act.mutate(asking)}
                    >
                      {words[asking]}
                    </Button>
                  </Group>
                </Stack>
              ) : (
                <Group justify="flex-end">
                  {r.allowedActions.map((a) => (
                    <Button key={a} variant={a === 'APPROVE' ? 'filled' : 'light'} color={a === 'APPROVE' ? undefined : a === 'CANCEL' ? 'gray' : 'red'} onClick={() => (a === 'CANCEL' ? act.mutate(a) : setAsking(a))}>
                      {words[a]}
                    </Button>
                  ))}
                </Group>
              )}
            </Stack>
          )
        }}
      </QueryState>
    </Modal>
  )
}

export function ReleaseTable({ items, onOpen, showAutomation = true }: { items: Release[]; onOpen: (id: string) => void; showAutomation?: boolean }) {
  return (
    <Table.ScrollContainer minWidth={700}>
      <Table striped highlightOnHover>
        <Table.Thead>
          <Table.Tr>
            {showAutomation && <Table.Th>Automation</Table.Th>}
            <Table.Th>Version</Table.Th>
            <Table.Th>Environment</Table.Th>
            <Table.Th>State</Table.Th>
            <Table.Th>Asked for by</Table.Th>
            <Table.Th>When</Table.Th>
            <Table.Th />
          </Table.Tr>
        </Table.Thead>
        <Table.Tbody>
          {items.map((r) => (
            <Table.Tr key={r.id}>
              {showAutomation && <Table.Td>{r.automationName}</Table.Td>}
              <Table.Td>v{r.versionNumber}</Table.Td>
              <Table.Td>{r.environmentName}</Table.Td>
              <Table.Td>
                <ReleaseBadge status={r.status} />
              </Table.Td>
              <Table.Td>
                <Text size="sm">{r.requestedBy}</Text>
              </Table.Td>
              <Table.Td>
                <Text size="sm">{formatDateTime(r.activatedAt ?? r.requestedAt)}</Text>
              </Table.Td>
              <Table.Td>
                <Button size="xs" variant={r.allowedActions.includes('APPROVE') ? 'filled' : 'subtle'} onClick={() => onOpen(r.id)}>
                  {r.allowedActions.includes('APPROVE') ? 'Decide' : 'Open'}
                </Button>
              </Table.Td>
            </Table.Tr>
          ))}
        </Table.Tbody>
      </Table>
    </Table.ScrollContainer>
  )
}

/** On the page of an automation: which version runs where, and the way to change it. */
export function ReleasesPanel({
  tenantId,
  automationId,
  automationName,
  versions,
  canRequest,
}: {
  tenantId: string
  automationId: string
  automationName: string
  versions: AutomationVersion[]
  canRequest: boolean
}) {
  const api = useApi()
  const [open, setOpen] = useState<string | null>(null)
  const [version, setVersion] = useState<number | null>(null)
  const releases = useQuery({
    queryKey: ['tenant', tenantId, 'releases', 'automation', automationId],
    queryFn: () => api.get<Page<Release>>(tenantApi(tenantId, `/releases?automationId=${automationId}&size=10`)),
  })
  const newest = versions.filter((v) => v.status === 'PUBLISHED' && v.definitionHash).reduce((most, v) => Math.max(most, v.versionNumber), 0)
  return (
    <div>
      <Group justify="space-between" mb="sm">
        <Title order={4}>Releases</Title>
        {canRequest && newest > 0 && (
          <Button size="xs" variant="light" onClick={() => setVersion(newest)}>
            Release v{newest}
          </Button>
        )}
      </Group>
      <QueryState query={releases}>
        {(p) => (p.items.length === 0 ? <EmptyState>Not released for any environment.</EmptyState> : <ReleaseTable items={p.items} onOpen={setOpen} showAutomation={false} />)}
      </QueryState>
      {version !== null && (
        <RequestReleaseModal
          tenantId={tenantId}
          automationId={automationId}
          automationName={automationName}
          version={version}
          onClose={(created) => {
            setVersion(null)
            if (created) setOpen(created.id)
          }}
        />
      )}
      {open && <ReleaseModal tenantId={tenantId} releaseId={open} onClose={() => setOpen(null)} />}
    </div>
  )
}
