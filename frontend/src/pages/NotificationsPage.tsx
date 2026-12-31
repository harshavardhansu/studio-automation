import { Anchor, Badge, Button, Card, Group, Pagination, SegmentedControl, Stack, Text } from '@mantine/core'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { Link } from 'react-router'
import { useApi } from '../api/client'
import { tenantApi, useTenantId } from '../api/hooks'
import type { Notification, Page } from '../api/types'
import { EmptyState, PageHeader, QueryState } from '../components/common'
import { formatDateTime, useActionMutation } from '../components/helpers'

const PAGE_SIZE = 25
const severityColor = { INFO: 'blue', WARNING: 'orange', CRITICAL: 'red' } as const

/** The page a message is about. */
function target(tenantId: string, n: Notification): string | null {
  const paths: Record<string, string> = { approval: 'approvals', review: `reviews/${n.resourceId}`, execution: `executions/${n.resourceId}`, release: `releases?status=ALL&release=${n.resourceId}`, alert: 'monitoring', connection: 'connections' }
  return n.resourceType && paths[n.resourceType] ? `/t/${tenantId}/${paths[n.resourceType]}` : null
}

export function NotificationsPage() {
  const tenantId = useTenantId()
  const api = useApi()
  const [filter, setFilter] = useState<'all' | 'unread'>('all')
  const [page, setPage] = useState(1)
  const notifications = useQuery({
    queryKey: ['tenant', tenantId, 'notifications', filter, page],
    queryFn: () =>
      api.get<Page<Notification>>(
        tenantApi(tenantId, `/notifications?unreadOnly=${filter === 'unread'}&page=${page - 1}&size=${PAGE_SIZE}`),
      ),
  })
  const invalidate = [['tenant', tenantId, 'notifications']]
  const markRead = useActionMutation({
    action: (id: string) => api.post<void>(tenantApi(tenantId, `/notifications/${id}/read`)),
    invalidate,
  })
  const markAll = useActionMutation({
    action: () => api.post<void>(tenantApi(tenantId, '/notifications/read-all')),
    invalidate,
    successMessage: 'All notifications marked as read',
  })

  return (
    <>
      <PageHeader
        title="Notifications"
        description="Messages for you in this tenant."
        actions={
          <Button variant="default" loading={markAll.isPending} onClick={() => markAll.mutate(undefined)}>
            Mark all read
          </Button>
        }
      />
      <SegmentedControl
        mb="md"
        data={[
          { value: 'all', label: 'All' },
          { value: 'unread', label: 'Unread' },
        ]}
        value={filter}
        onChange={(value) => {
          setFilter(value as 'all' | 'unread')
          setPage(1)
        }}
      />
      <QueryState query={notifications}>
        {(result) =>
          result.items.length === 0 ? (
            <EmptyState>Nothing here.</EmptyState>
          ) : (
            <Stack gap="sm">
              {result.items.map((n) => (
                <Card key={n.id} withBorder padding="md" bg={n.readAt ? 'transparent' : undefined}>
                  <Group justify="space-between" align="flex-start" wrap="nowrap">
                    <Stack gap={4}>
                      <Group gap="xs">
                        <Badge size="xs" color={severityColor[n.severity]} variant="light">
                          {n.severity}
                        </Badge>
                        <Text size="sm" fw={n.readAt ? 400 : 600}>
                          {target(tenantId, n) ? (
                            <Anchor component={Link} to={target(tenantId, n)!} inherit onClick={() => !n.readAt && markRead.mutate(n.id)}>
                              {n.title}
                            </Anchor>
                          ) : (
                            n.title
                          )}
                        </Text>
                      </Group>
                      <Text size="sm">{n.body}</Text>
                      <Text size="xs" c="dimmed">
                        {formatDateTime(n.createdAt)}
                      </Text>
                    </Stack>
                    {!n.readAt && (
                      <Button size="xs" variant="subtle" style={{ flexShrink: 0 }} onClick={() => markRead.mutate(n.id)}>
                        Mark read
                      </Button>
                    )}
                  </Group>
                </Card>
              ))}
              {result.totalItems > PAGE_SIZE && (
                <Pagination total={Math.ceil(result.totalItems / PAGE_SIZE)} value={page} onChange={setPage} />
              )}
            </Stack>
          )
        }
      </QueryState>
    </>
  )
}
