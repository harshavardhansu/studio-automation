import { Alert, Anchor, Card, Group, SimpleGrid, Stack, Text, Title } from '@mantine/core'
import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router'
import { useApi } from '../api/client'
import { tenantApi, useMe, useTenantId } from '../api/hooks'
import type { Dashboard } from '../api/types'
import { PageHeader, QueryState, StatusBadge } from '../components/common'

function Stat({ label, value, to }: { label: string; value: number | null | undefined; to?: string }) {
  if (value === null || value === undefined) return null
  return (
    <Card withBorder padding="lg">
      <Text size="sm" c="dimmed">
        {label}
      </Text>
      <Title order={2} mt={4}>
        {to ? (
          <Anchor component={Link} to={to} inherit underline="never">
            {value}
          </Anchor>
        ) : (
          value
        )}
      </Title>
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
  const tenant = me.data?.tenants.find((t) => t.id === tenantId)
  const base = `/t/${tenantId}`

  return (
    <>
      <PageHeader title="Dashboard" description={tenant ? `${tenant.name} · ${tenant.organizationName}` : undefined} />
      <QueryState query={dashboard}>
        {(d) => (
          <Stack gap="lg">
            <SimpleGrid cols={{ base: 1, xs: 2, md: 4 }}>
              <Stat label="Active workspaces" value={d.workspaces} to={`${base}/workspaces`} />
              <Stat label="Active projects" value={d.projects} />
              <Stat label="Active automations" value={d.automations?.active} to={`${base}/automations`} />
              <Stat label="Environments" value={d.environments} to={`${base}/environments`} />
              <Stat label="Members" value={d.members} to={`${base}/access`} />
              <Stat label="Published versions" value={d.automations?.publishedVersions} />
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

            <Card withBorder padding="lg">
              <Text fw={500} mb="xs">
                Execution overview
              </Text>
              {d.executions.available ? null : (
                <Alert color="gray" variant="light">
                  {d.executions.note} No execution data is shown until real executions exist.
                </Alert>
              )}
            </Card>
          </Stack>
        )}
      </QueryState>
    </>
  )
}
