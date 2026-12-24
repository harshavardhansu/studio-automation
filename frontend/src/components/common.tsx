import { Alert, Badge, Center, Group, Loader, Stack, Text, Title } from '@mantine/core'
import type { ReactNode } from 'react'
import { errorMessage } from '../api/client'

export function PageHeader({ title, description, actions }: { title: string; description?: string; actions?: ReactNode }) {
  return (
    <Group justify="space-between" align="flex-start" mb="lg" wrap="wrap">
      <Stack gap={4}>
        <Title order={2}>{title}</Title>
        {description && (
          <Text c="dimmed" size="sm">
            {description}
          </Text>
        )}
      </Stack>
      {actions && <Group gap="sm">{actions}</Group>}
    </Group>
  )
}

/** Renders loading and error states of a query; children render only when data is present. */
export function QueryState<T>({
  query,
  children,
}: {
  query: { isPending: boolean; error: unknown; data: T | undefined }
  children: (data: T) => ReactNode
}) {
  if (query.isPending) {
    return (
      <Center py="xl">
        <Loader size="sm" />
      </Center>
    )
  }
  if (query.error) {
    return (
      <Alert color="red" title="Could not load data">
        {errorMessage(query.error)}
      </Alert>
    )
  }
  return <>{query.data !== undefined && children(query.data)}</>
}

export function EmptyState({ children }: { children: ReactNode }) {
  return (
    <Text c="dimmed" ta="center" py="xl" size="sm">
      {children}
    </Text>
  )
}

const statusColors: Record<string, string> = {
  OK: 'green',
  TESTING: 'blue',
  ACTIVE: 'green',
  ARCHIVED: 'gray',
  SUSPENDED: 'orange',
  DISABLED: 'red',
  PENDING: 'yellow',
  DRAFT: 'blue',
  PUBLISHED: 'green',
  RETIRED: 'gray',
  SUCCESS: 'green',
  DENIED: 'orange',
  FAILURE: 'red',
  LOW: 'gray',
  MEDIUM: 'blue',
  HIGH: 'orange',
  CRITICAL: 'red',
  DEVELOPMENT: 'cyan',
  TEST: 'violet',
  STAGING: 'grape',
  PRODUCTION: 'red',
  STOPPED: 'red',
  OPEN: 'blue',
  ACKNOWLEDGED: 'yellow',
  // Executions
  CREATED: 'gray',
  VALIDATING: 'gray',
  QUEUED: 'gray',
  DISPATCHED: 'indigo',
  RUNNING: 'blue',
  WAITING_FOR_APPROVAL: 'yellow',
  RETRYING: 'orange',
  COMPENSATING: 'orange',
  SUCCEEDED: 'green',
  FAILED: 'red',
  CANCELLED: 'gray',
  TIMED_OUT: 'red',
  UNKNOWN: 'grape',
  NEEDS_REVIEW: 'grape',
  // Documents and questions to assistants
  ACCEPTED: 'green',
  UNRELIABLE: 'orange',
  DONE: 'green',
  // Migration
  IMPORTED: 'blue',
  CONVERTED: 'indigo',
  LIVE: 'green',
  ROLLED_BACK: 'orange',
  EXCLUDED: 'gray',
  CLOSED: 'gray',
  // Steps, waits and work items
  COMPLETED: 'green',
  SKIPPED: 'gray',
  WAITING: 'yellow',
  RESOLVED: 'green',
  NEW: 'blue',
  IN_PROGRESS: 'blue',
  RETRY_PENDING: 'orange',
  DEAD_LETTER: 'grape',
  PAUSED: 'yellow',
  APPROVED: 'green',
  REJECTED: 'red',
  // Trigger events
  FIRED: 'green',
  MISSED: 'orange',
  SKIPPED_CALENDAR: 'gray',
  ENABLED: 'green',
  UPDATED: 'blue',
  // Workers and worker tasks
  ONLINE: 'green',
  OFFLINE: 'gray',
  MAINTENANCE: 'yellow',
  QUARANTINED: 'red',
  REVOKED: 'dark',
  PENDING_REGISTRATION: 'blue',
  ASSIGNED: 'indigo',
  ATTENDED: 'cyan',
  UNATTENDED: 'gray',
}

export function StatusBadge({ value }: { value: string }) {
  return (
    <Badge color={statusColors[value] ?? 'gray'} variant="light">
      {value.replaceAll('_', ' ')}
    </Badge>
  )
}
