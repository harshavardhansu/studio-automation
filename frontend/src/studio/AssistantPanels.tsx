import { Alert, Badge, Button, Group, Modal, Select, Stack, Text, Textarea } from '@mantine/core'
import { IconSparkles } from '@tabler/icons-react'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { useAssistant } from '../api/assistants'
import { useApi } from '../api/client'
import { tenantApi, useAccess } from '../api/hooks'
import type { Advice } from '../api/types'
import { AiLabel } from '../components/Explanation'
import { many } from '../components/helpers'
import { stableStringify } from './model'
import type { WorkflowDefinition } from './types'

type Drafted = { definition: WorkflowDefinition; note: string; problems: string[] }
type Reviewed = { recommendations: { activity: string | null; advice: string; reason: string }[] }

/** Drafts a workflow from a description. The result replaces the editor's content only when the author says so. */
export function DraftModal({ opened, onClose, tenantId, automationId, onUse }: { opened: boolean; onClose: () => void; tenantId: string; automationId: string; onUse: (definition: WorkflowDefinition) => void }) {
  const [wish, setWish] = useState('')
  const designer = useAssistant<Drafted>(tenantId, 'workflow-designer')
  const { question } = designer
  return (
    <Modal opened={opened} onClose={onClose} title="Draft a workflow from a description" size="lg">
      <Stack>
        <Textarea label="What should the workflow do?" description="Say what starts it, what it uses, what has to be checked and who decides. The AI model gets this text and the names of your connections, roles and document types, but no credentials and no data." value={wish} onChange={(e) => setWish(e.currentTarget.value)} autosize minRows={4} maxLength={5000} />
        {designer.models.length === 0 && <Alert color="yellow">Connect an AI model on the Connections page first.</Alert>}
        <Group justify="flex-end" align="flex-end">
          {designer.models.length > 1 && <Select aria-label="AI model" data={designer.models.map((m) => ({ value: m.id, label: m.name }))} value={designer.chosen} onChange={designer.choose} allowDeselect={false} />}
          <Button color="violet" leftSection={<IconSparkles size={16} />} disabled={wish.trim().length < 10 || !designer.chosen} loading={designer.waiting} onClick={() => designer.ask({ automationId, wish })}>
            {question?.answer ? 'Draft again' : 'Draft'}
          </Button>
        </Group>
        {designer.waiting && (
          <Text size="sm" c="dimmed">
            {question && question.round > 1 ? `The platform found problems in the draft; the designer corrects them (round ${question.round} of 3).` : 'This can take a minute.'}
          </Text>
        )}
        {question?.status === 'FAILED' && <Alert color="orange">{question.error}</Alert>}
        {question?.answer && !designer.waiting && (
          <Stack gap="xs">
            <AiLabel model={question.model} />
            <Text size="sm">{question.answer.note}</Text>
            <Text size="sm">
              {many(question.answer.definition.nodes.length, 'activity', 'activities')}.{' '}
              {question.answer.problems.length === 0 ? 'The platform found no errors, which does not mean that it does what you want.' : `${many(question.answer.problems.length, 'problem is', 'problems are')} left for you to solve.`}
            </Text>
            <Group justify="flex-end">
              <Button
                onClick={() => {
                  onUse(question.answer!.definition)
                  onClose()
                }}
              >
                Open in the editor
              </Button>
            </Group>
          </Stack>
        )}
      </Stack>
    </Modal>
  )
}

/** Recommendations: by rules at once, and from a language model on request. */
export function AdvicePanel({ tenantId, automationId, workspaceId, definition, nodeLabel, onSelect }: { tenantId: string; automationId: string; workspaceId: string; definition: WorkflowDefinition; nodeLabel: (id: string) => string; onSelect: (nodeId: string | null) => void }) {
  const api = useApi()
  const { permissions } = useAccess(tenantId)
  const content = stableStringify({ ...definition, layout: undefined })
  const advice = useQuery({
    queryKey: ['tenant', tenantId, 'automations', automationId, 'advice', content],
    queryFn: () => api.post<Advice[]>(tenantApi(tenantId, `/automations/${automationId}/workflow/advice`), { definition }),
    placeholderData: (previous) => previous,
    retry: false,
  })
  const reviewer = useAssistant<Reviewed>(tenantId, 'workflow-reviewer')
  const { question } = reviewer
  return (
    <Stack gap={6} p="xs">
      {(advice.data ?? []).map((a, i) => (
        <Group key={i} gap="xs" wrap="nowrap" style={{ cursor: a.nodeId ? 'pointer' : undefined }} onClick={() => a.nodeId && onSelect(a.nodeId)}>
          <Badge size="xs" color={a.severity === 'WARNING' ? 'orange' : 'blue'} style={{ flexShrink: 0 }}>
            {a.severity === 'WARNING' ? 'important' : 'hint'}
          </Badge>
          <Text size="xs">{a.message}</Text>
        </Group>
      ))}
      {advice.data?.length === 0 && (
        <Text size="xs" c="dimmed">
          The platform's rules have no recommendations. Errors are listed under Problems.
        </Text>
      )}
      {permissions.can('assistant:use', workspaceId) && reviewer.models.length > 0 && (
        <Group gap="xs">
          <Button size="compact-xs" variant="light" color="violet" leftSection={<IconSparkles size={14} />} loading={reviewer.waiting} onClick={() => reviewer.ask({ automationId, definition })}>
            Ask the workflow reviewer
          </Button>
          <Text size="xs" c="dimmed">
            Sends this workflow to the AI model.
          </Text>
        </Group>
      )}
      {question?.status === 'FAILED' && (
        <Text size="xs" c="orange">
          {question.error}
        </Text>
      )}
      {question?.answer && (
        <>
          <AiLabel model={question.model} />
          {question.answer.recommendations.length === 0 && <Text size="xs">No recommendations.</Text>}
          {question.answer.recommendations.map((r, i) => (
            <Text key={i} size="xs" style={{ cursor: r.activity ? 'pointer' : undefined }} onClick={() => r.activity && onSelect(r.activity)}>
              <b>{r.activity ? nodeLabel(r.activity) : 'Workflow'}:</b> {r.advice}{' '}
              <Text span size="xs" c="dimmed">
                {r.reason}
              </Text>
            </Text>
          ))}
        </>
      )}
    </Stack>
  )
}
