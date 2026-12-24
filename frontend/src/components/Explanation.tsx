import { Alert, Badge, Button, Card, Group, List, Select, Stack, Text } from '@mantine/core'
import { IconSparkles } from '@tabler/icons-react'
import { useQuery } from '@tanstack/react-query'
import { useAssistant } from '../api/assistants'
import { useApi } from '../api/client'
import { tenantApi, useAccess } from '../api/hooks'
import type { Execution, KnownCause } from '../api/types'

type Analysis = {
  summary: string
  likelyCause: string
  area: string
  evidence: string[]
  suggestions: { action: string; reason: string }[]
  /** False when no passage of the execution supports the cause. */
  supported: boolean
}

/** Marks what a language model wrote, so nobody takes it for a fact of the platform. */
export function AiLabel({ model }: { model: string | null }) {
  return (
    <Badge color="violet" variant="light" leftSection={<IconSparkles size={12} />} tt="none">
      Written by AI{model ? ` (${model})` : ''}
    </Badge>
  )
}

/** Why an execution failed: what the platform knows, and on request what a language model thinks. */
export function Explanation({ tenantId, execution }: { tenantId: string; execution: Execution }) {
  const api = useApi()
  const { permissions } = useAccess(tenantId)
  const known = useQuery({
    queryKey: ['tenant', tenantId, 'executions', execution.id, 'known-cause'],
    queryFn: () => api.get<KnownCause | null>(tenantApi(tenantId, `/executions/${execution.id}/known-cause`)),
    staleTime: Infinity,
  })
  const analyst = useAssistant<Analysis>(tenantId, 'failure-analyst')
  const mayAsk = permissions.can('assistant:use', execution.workspaceId) && analyst.models.length > 0
  const { question } = analyst
  if (!known.data && !mayAsk) return null
  return (
    <Card withBorder padding="lg">
      <Stack gap="sm">
        {known.data && (
          <div>
            <Text size="sm">{known.data.meaning}</Text>
            <List size="sm" mt={4}>
              {known.data.advice.map((a) => (
                <List.Item key={a}>{a}</List.Item>
              ))}
            </List>
          </div>
        )}
        {mayAsk && !question?.answer && (
          <Group align="flex-end">
            <Button variant="light" color="violet" leftSection={<IconSparkles size={16} />} loading={analyst.waiting} onClick={() => analyst.ask({ executionId: execution.id })}>
              Ask the failure analyst
            </Button>
            {analyst.models.length > 1 && <Select aria-label="AI model" data={analyst.models.map((m) => ({ value: m.id, label: m.name }))} value={analyst.chosen} onChange={analyst.choose} allowDeselect={false} />}
            <Text size="xs" c="dimmed" style={{ flex: 1, minWidth: 220 }}>
              Sends the error, the steps and the log to the AI model, but no values of variables. Changes nothing.
            </Text>
          </Group>
        )}
        {question?.status === 'FAILED' && <Alert color="orange">{question.error}</Alert>}
        {question?.answer && (
          <Stack gap="xs">
            <Group gap="xs">
              <AiLabel model={question.model} />
              {!question.answer.supported && (
                <Badge color="orange" variant="light" tt="none">
                  A guess: nothing in the execution supports it
                </Badge>
              )}
            </Group>
            <Text size="sm">{question.answer.summary}</Text>
            <Text size="sm">
              <b>Likely cause:</b> {question.answer.likelyCause}
            </Text>
            {question.answer.evidence.map((e, i) => (
              <Text key={i} size="xs" ff="monospace" c="dimmed">
                “{e}”
              </Text>
            ))}
            <List size="sm">
              {question.answer.suggestions.map((s, i) => (
                <List.Item key={i}>
                  {s.action}{' '}
                  <Text span size="sm" c="dimmed">
                    {s.reason}
                  </Text>
                </List.Item>
              ))}
            </List>
          </Stack>
        )}
      </Stack>
    </Card>
  )
}
