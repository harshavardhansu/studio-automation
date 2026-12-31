import { Alert, Badge, Center, Group, Loader, SimpleGrid, Stack, Table, Text, Title, VisuallyHidden, type BadgeProps, type TableProps } from '@mantine/core'
import { Children, useEffect, useRef, useState, type ReactNode } from 'react'
import { errorMessage } from '../api/client'

export function PageHeader({ title, description, actions }: { title: string; description?: string; actions?: ReactNode }) {
  return (
    <Group justify="space-between" align="flex-start" mb="lg" wrap="wrap">
      <Stack gap={4}>
        <Title order={1} size="h2">
          {title}
        </Title>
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

/** Fields side by side. On a phone their words would be cut off, so there only {onPhones} share a line. */
export function Row({ onPhones = 1, children }: { onPhones?: number; children: ReactNode }) {
  return (
    <SimpleGrid cols={{ base: onPhones, xs: Children.toArray(children).length }} verticalSpacing="sm">
      {children}
    </SimpleGrid>
  )
}

/** Renders loading and error states of a query; children render only when data is present. */
export function QueryState<T>({
  query,
  page,
  children,
}: {
  query: { isPending: boolean; error: unknown; data: T | undefined }
  /** The title for a page that has nothing else to show when loading fails. */
  page?: string
  children: (data: T) => ReactNode
}) {
  if (query.isPending) {
    return <Loading />
  }
  if (query.error) {
    return (
      <>
        {page && <PageHeader title={page} />}
        <Alert color="red" title="Could not load data">
          {errorMessage(query.error)}
        </Alert>
      </>
    )
  }
  return <>{query.data !== undefined && children(query.data)}</>
}

/** While something is loading. */
export function Loading() {
  return (
    <Center py="xl">
      <Loader size="sm" aria-label="Loading" role="status" />
    </Center>
  )
}

/** A word that people chose themselves, such as a tag or the name of a group: shown as they wrote it, not in capitals. */
export function OwnWord({ children, ...props }: BadgeProps & { children: ReactNode }) {
  return (
    <Badge variant="outline" tt="none" {...props}>
      {children}
    </Badge>
  )
}

/** The head of a column that only has buttons. Screen readers say its name. */
export function ButtonsHead() {
  return (
    <Table.Th>
      <VisuallyHidden>Actions</VisuallyHidden>
    </Table.Th>
  )
}

/** A table that scrolls sideways on a narrow screen, instead of making the whole page wider. */
export function WideTable({ minWidth = 0, ...props }: TableProps & { minWidth?: number }) {
  const viewport = useRef<HTMLDivElement>(null)
  const [scrolls, setScrolls] = useState(false)
  // Without a mouse, a table can only be scrolled when it can be reached with the Tab key.
  useEffect(() => {
    const box = viewport.current
    if (!box) return
    const observer = new ResizeObserver(() => setScrolls(box.scrollWidth > box.clientWidth + 1))
    observer.observe(box)
    if (box.firstElementChild) observer.observe(box.firstElementChild)
    return () => observer.disconnect()
  }, [])
  return (
    <Table.ScrollContainer minWidth={minWidth} scrollAreaProps={{ viewportRef: viewport, viewportProps: scrolls ? { tabIndex: 0, role: 'group', 'aria-label': 'Table, scrolls sideways' } : {} }}>
      <Table {...props} />
    </Table.ScrollContainer>
  )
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
