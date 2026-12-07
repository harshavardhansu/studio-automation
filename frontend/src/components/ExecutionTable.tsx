import { Anchor, Group, Table, Text } from '@mantine/core'
import { Link } from 'react-router'
import type { Execution } from '../api/types'
import { StatusBadge } from './common'
import { formatDuration, triggerLabel } from './executions'
import { formatDateTime } from './helpers'

/** A table of executions; reused on the automation page. */
export function ExecutionTable({ tenantId, items, showAutomation = true }: { tenantId: string; items: Execution[]; showAutomation?: boolean }) {
  return (
    <Table.ScrollContainer minWidth={760}>
      <Table striped highlightOnHover>
        <Table.Thead>
          <Table.Tr>
            <Table.Th>Execution</Table.Th>
            {showAutomation && <Table.Th>Automation</Table.Th>}
            <Table.Th>Status</Table.Th>
            <Table.Th>Trigger</Table.Th>
            <Table.Th>Created</Table.Th>
            <Table.Th>Duration</Table.Th>
          </Table.Tr>
        </Table.Thead>
        <Table.Tbody>
          {items.map((e) => (
            <Table.Tr key={e.id}>
              <Table.Td>
                <Anchor component={Link} to={`/t/${tenantId}/executions/${e.id}`} size="sm" ff="monospace">
                  {e.id.slice(-12)}
                </Anchor>
              </Table.Td>
              {showAutomation && (
                <Table.Td>
                  <Text size="sm">
                    {e.automationName} <Text span c="dimmed" size="xs">v{e.versionNumber}</Text>
                  </Text>
                  {e.environmentName && (
                    <Text size="xs" c="dimmed">
                      {e.environmentName}
                    </Text>
                  )}
                </Table.Td>
              )}
              <Table.Td>
                <Group gap={4} wrap="nowrap">
                  <StatusBadge value={e.status} />
                  {e.paused && <StatusBadge value="PAUSED" />}
                </Group>
              </Table.Td>
              <Table.Td>
                <Text size="sm">{triggerLabel(e)}</Text>
              </Table.Td>
              <Table.Td>
                <Text size="sm">{formatDateTime(e.createdAt)}</Text>
              </Table.Td>
              <Table.Td>
                <Text size="sm">{formatDuration(e.durationMillis)}</Text>
              </Table.Td>
            </Table.Tr>
          ))}
        </Table.Tbody>
      </Table>
    </Table.ScrollContainer>
  )
}

