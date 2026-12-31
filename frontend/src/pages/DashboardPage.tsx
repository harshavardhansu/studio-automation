import { Anchor, Card, Group, SimpleGrid, Stack, Text } from '@mantine/core'
import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router'
import { useApi } from '../api/client'
import { tenantApi, useAccess, useMe, useTenantId } from '../api/hooks'
import type { AlertSummary } from '../api/operations'
import type { ExecutionSummary, Dashboard } from '../api/types'
import { PageHeader, QueryState, StatusBadge } from '../components/common'

function Stat({ label, value, to }: { label: string; value: number | null | undefined; to?: string }) {
  if (value === null || value === undefined) return null
  return (
    <Card withBorder p={{ base: 'sm', xs: 'lg' }}>
      <Text size="sm" c="dimmed">
        {label}
      </Text>
      <Text component="div" fz="h2" fw={700} mt={4}>
        {to ? (
          <Anchor component={Link} to={to} inherit underline="never">
            {value}
          </Anchor>
        ) : (
          value
        )}
      </Text>
    </Card>
  )
}

export function DashboardPage() {
  const tenantId = useTenantId()
  const api = useApi()
  const me = useMe()
  const dashboard = useQuery({
    queryKey: ['tenant', tenantId, 'dashboard'],
    queryFn: () => api.get<Dashboard>(tenantApi(tenantId, '/dashboard')),
  })
  const summary = useQuery({
    queryKey: ['tenant', tenantId, 'executions', 'summary'],
    queryFn: () => api.get<ExecutionSummary>(tenantApi(tenantId, '/executions/summary')),
    refetchInterval: 10_000,
  })
  const { permissions } = useAccess(tenantId)
  const alerts = useQuery({
    queryKey: ['tenant', tenantId, 'alerts', 'summary'],
    queryFn: () => api.get<AlertSummary>(tenantApi(tenantId, '/alerts/summary')),
    enabled: permissions.canAnywhere('monitor:read'),
    refetchInterval: 30_000,
  })
  const tenant = me.data?.tenants.find((t) => t.id === tenantId)
  const base = `/t/${tenantId}`

  return (
    <>
      <PageHeader title="Dashboard" description={tenant ? `${tenant.name} · ${tenant.organizationName}` : undefined} />
      <QueryState query={dashboard}>
        {(d) => (
          <Stack gap="lg">
            <SimpleGrid cols={{ base: 2, md: 4 }} spacing={{ base: 'xs', xs: 'md' }}>
              <Stat label="Active workspaces" value={d.workspaces} to={`${base}/workspaces`} />
              <Stat label="Active projects" value={d.projects} />
              <Stat label="Active automations" value={d.automations?.active} to={`${base}/automations`} />
              <Stat label="Environments" value={d.environments} to={`${base}/environments`} />
              <Stat label="Members" value={d.members} to={`${base}/access`} />
              <Stat label="Published versions" value={d.automations?.publishedVersions} />
              <Stat label="Open alerts" value={alerts.data?.open} to={`${base}/monitoring`} />
            </SimpleGrid>

            {d.automations && (
              <Card withBorder padding="lg">
                <Text fw={500} mb="sm">
                  Active automations by criticality
                </Text>
                <Group gap="lg">
                  {Object.entries(d.automations.byCriticality).map(([level, count]) => (
                    <Group key={level} gap={6}>
                      <StatusBadge value={level} />
                      <Text fw={600}>{count}</Text>
                    </Group>
                  ))}
                </Group>
              </Card>
            )}

            {summary.data && (
              <Card withBorder padding="lg">
                <Group justify="space-between" mb="sm">
                  <Text fw={500}>Executions</Text>
                  {permissions.canAnywhere('insight:read') && (
                    <Anchor component={Link} to={`${base}/insights`} size="sm">
                      Insights
                    </Anchor>
                  )}
                </Group>
                <SimpleGrid cols={{ base: 2, md: 5 }} spacing={{ base: 'xs', xs: 'md' }}>
                  <Stat label="Active now" value={summary.data.active} to={`${base}/executions?status=RUNNING&status=QUEUED&status=DISPATCHED&status=RETRYING&status=WAITING_FOR_APPROVAL`} />
                  <Stat label="Waiting for approval" value={summary.data.waitingForApproval} to={`${base}/approvals`} />
                  <Stat label="Succeeded (24 h)" value={summary.data.succeeded24h} to={`${base}/executions?status=SUCCEEDED`} />
                  <Stat label="Failed or timed out (24 h)" value={summary.data.failed24h} to={`${base}/executions?status=FAILED&status=TIMED_OUT`} />
                  <Stat label="Need review (24 h)" value={summary.data.needsReview} to={`${base}/executions?status=NEEDS_REVIEW`} />
                </SimpleGrid>
              </Card>
            )}
          </Stack>
        )}
      </QueryState>
    </>
  )
}
