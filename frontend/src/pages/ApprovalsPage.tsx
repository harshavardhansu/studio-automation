import { Anchor, Button, Card, Group, Stack, Text, Textarea } from '@mantine/core'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { Link } from 'react-router'
import { useApi } from '../api/client'
import { tenantApi, useTenantId } from '../api/hooks'
import type { Approval } from '../api/types'
import { EmptyState, PageHeader, QueryState } from '../components/common'
import { formatDateTime, useActionMutation } from '../components/helpers'

function ApprovalCard({ tenantId, approval }: { tenantId: string; approval: Approval }) {
  const api = useApi()
  const [comment, setComment] = useState('')
  const decide = useActionMutation({
    action: (decision: 'APPROVED' | 'REJECTED') =>
      api.post<Approval>(tenantApi(tenantId, `/approvals/${approval.id}/decision`), { decision, comment }),
    invalidate: [['tenant', tenantId, 'approvals'], ['tenant', tenantId, 'notifications'], ['tenant', tenantId, 'executions']],
    successMessage: (a) => `${a.resolution?.decision === 'APPROVED' ? 'Approved' : 'Rejected'}: ${a.title}`,
  })
  return (
    <Card withBorder padding="lg">
      <Group justify="space-between" align="flex-start">
        <Stack gap={2}>
          <Text fw={600}>{approval.title}</Text>
          <Text size="sm" c="dimmed">
            {approval.automationName} v{approval.versionNumber} ·{' '}
            <Anchor component={Link} to={`/t/${tenantId}/executions/${approval.executionId}`} inherit>
              execution {approval.executionId.slice(-12)}
            </Anchor>
          </Text>
        </Stack>
        <Stack gap={0} align="flex-end">
          <Text size="xs" c="dimmed">
            Requested {formatDateTime(approval.requestedAt)}
          </Text>
          {approval.dueAt && (
            <Text size="xs" c="orange">
              Times out {formatDateTime(approval.dueAt)}
            </Text>
          )}
        </Stack>
      </Group>
      {approval.instructions && (
        <Text size="sm" mt="sm" style={{ whiteSpace: 'pre-wrap' }}>
          {approval.instructions}
        </Text>
      )}
      <Textarea
        mt="md"
        label="Comment"
        description="Stored with the decision and passed to the workflow."
        value={comment}
        onChange={(e) => setComment(e.currentTarget.value)}
        maxLength={4000}
        autosize
        minRows={2}
      />
      <Group justify="flex-end" mt="md">
        <Button color="red" variant="light" loading={decide.isPending && decide.variables === 'REJECTED'} onClick={() => decide.mutate('REJECTED')}>
          Reject
        </Button>
        <Button color="green" loading={decide.isPending && decide.variables === 'APPROVED'} onClick={() => decide.mutate('APPROVED')}>
          Approve
        </Button>
      </Group>
    </Card>
  )
}

function ReviewCard({ tenantId, approval }: { tenantId: string; approval: Approval }) {
  return (
    <Card withBorder padding="lg">
      <Group justify="space-between">
        <Stack gap={2}>
          <Text fw={600}>{approval.title}</Text>
          <Text size="sm" c="dimmed">
            {approval.automationName} v{approval.versionNumber} · document to check · requested {formatDateTime(approval.requestedAt)}
          </Text>
        </Stack>
        <Button component={Link} to={`/t/${tenantId}/reviews/${approval.id}`}>
          Check document
        </Button>
      </Group>
    </Card>
  )
}

export function ApprovalsPage() {
  const tenantId = useTenantId()
  const api = useApi()
  const inbox = useQuery({
    queryKey: ['tenant', tenantId, 'approvals'],
    queryFn: () => api.get<Approval[]>(tenantApi(tenantId, '/approvals')),
    refetchInterval: 10_000,
  })
  return (
    <>
      <PageHeader
        title="Approvals"
        description="Decisions and documents waiting for a role you hold. The execution continues as soon as you decide."
      />
      <QueryState query={inbox}>
        {(items) =>
          items.length === 0 ? (
            <EmptyState>Nothing is waiting for your decision.</EmptyState>
          ) : (
            <Stack>
              {items.map((a) =>
                a.kind === 'REVIEW' ? <ReviewCard key={a.id} tenantId={tenantId} approval={a} /> : <ApprovalCard key={a.id} tenantId={tenantId} approval={a} />,
              )}
            </Stack>
          )
        }
      </QueryState>
    </>
  )
}
