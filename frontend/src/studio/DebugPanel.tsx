import { Alert, Badge, Button, Code, Grid, Group, ScrollArea, Select, Stack, Table, Text, TextInput } from '@mantine/core'
import { IconPlayerPlay, IconPlayerSkipForward, IconPlayerStop } from '@tabler/icons-react'
import { useMutation, useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { ApiError, errorMessage, useApi } from '../api/client'
import { tenantApi } from '../api/hooks'
import type { Environment } from '../api/types'
import { many } from '../components/helpers'
import { parseInput } from './model'
import type { DebugRun, Step, ValidationIssue, WorkflowDefinition } from './types'

function formatValue(value: unknown): string {
  if (value === undefined) return ''
  return typeof value === 'string' ? JSON.stringify(value) : JSON.stringify(value)
}

const statusColors: Record<string, string> = {
  COMPLETED: 'green',
  FAILED: 'red',
  PAUSED: 'orange',
  SKIPPED: 'gray',
  RUNNING: 'blue',
}

export function DebugPanel({
  tenantId,
  automationId,
  definition,
  versionId,
  breakpoints,
  run,
  onRun,
  onInvalid,
  onSelectNode,
}: {
  tenantId: string
  automationId: string
  definition: WorkflowDefinition
  /** When viewing a published version, runs that version instead of the editor's definition. */
  versionId: string | null
  breakpoints: Set<string>
  run: DebugRun | null
  onRun: (run: DebugRun | null) => void
  onInvalid: (issues: ValidationIssue[]) => void
  onSelectNode: (nodeId: string) => void
}) {
  const api = useApi()
  const [inputs, setInputs] = useState<Record<string, string>>({})
  const [environmentId, setEnvironmentId] = useState<string | null>(null)
  const [selectedStep, setSelectedStep] = useState<number | null>(null)
  const environments = useQuery({
    queryKey: ['tenant', tenantId, 'environments'],
    queryFn: () => api.get<Environment[]>(tenantApi(tenantId, '/environments')),
  })
  const inArgs = (definition.arguments ?? []).filter((a) => a.direction === 'IN')
  const parsed = inArgs.map((a) => ({ arg: a, ...parseInput(inputs[a.name] ?? '', a) }))
  const inputErrors = parsed.filter((p) => p.error)

  const execute = useMutation({
    mutationFn: (skipBreakpointHits: number) =>
      api.post<DebugRun>(tenantApi(tenantId, `/automations/${automationId}/workflow/debug-runs`), {
        ...(versionId ? { source: versionId } : { definition }),
        inputs: Object.fromEntries(parsed.filter((p) => p.value !== undefined).map((p) => [p.arg.name, p.value])),
        environmentId,
        breakpoints: [...breakpoints],
        skipBreakpointHits,
      }),
    onSuccess: (result) => {
      onRun(result)
      const last = result.trace.steps.length - 1
      setSelectedStep(result.trace.status === 'PAUSED' && last >= 0 ? last : null)
      if (result.trace.pausedAt) onSelectNode(result.trace.pausedAt.nodeId)
    },
    onError: (error) => {
      if (error instanceof ApiError && Array.isArray(error.problem.issues)) onInvalid(error.problem.issues as ValidationIssue[])
    },
  })

  const trace = run?.trace
  const step: Step | undefined = selectedStep !== null ? trace?.steps[selectedStep] : undefined

  return (
    <Grid gap="sm" p="xs">
      <Grid.Col span={{ base: 12, md: 3 }}>
        <Stack gap="xs">
          {inArgs.length === 0 && (
            <Text size="xs" c="dimmed">
              This workflow has no inputs.
            </Text>
          )}
          {parsed.map(({ arg, error }) => (
            <TextInput
              key={arg.name}
              size="xs"
              label={`${arg.name} (${arg.type.toLowerCase()})`}
              required={arg.required && arg.defaultValue === undefined}
              placeholder={arg.defaultValue !== undefined ? `default ${JSON.stringify(arg.defaultValue)}` : undefined}
              value={inputs[arg.name] ?? ''}
              error={error}
              onChange={(e) => {
                const value = e.currentTarget.value
                setInputs((current) => ({ ...current, [arg.name]: value }))
              }}
              styles={{ input: { fontFamily: 'var(--mantine-font-family-monospace)' } }}
            />
          ))}
          <Select
            size="xs"
            label="Environment"
            description="Selects environment-specific configuration for parameters."
            placeholder="Defaults only"
            clearable
            data={(environments.data ?? []).filter((e) => e.status === 'ACTIVE').map((e) => ({ value: e.id, label: e.name }))}
            value={environmentId}
            onChange={setEnvironmentId}
          />
          <Group gap="xs">
            <Button
              size="xs"
              leftSection={<IconPlayerPlay size={14} />}
              loading={execute.isPending && execute.variables === 0}
              disabled={inputErrors.length > 0}
              onClick={() => execute.mutate(0)}
            >
              {trace?.status === 'PAUSED' ? 'Restart' : 'Run'}
            </Button>
            {trace?.status === 'PAUSED' && trace.pausedAt && (
              <Button
                size="xs"
                variant="light"
                leftSection={<IconPlayerSkipForward size={14} />}
                loading={execute.isPending && execute.variables !== 0}
                onClick={() => execute.mutate(trace.pausedAt!.breakpointHit)}
              >
                Continue
              </Button>
            )}
            {run && (
              <Button size="xs" variant="subtle" color="gray" leftSection={<IconPlayerStop size={14} />} onClick={() => onRun(null)}>
                Clear
              </Button>
            )}
          </Group>
          <Text size="xs" c="dimmed">
            Debug runs execute on the server, in memory, with the current {versionId ? 'version' : 'editor contents (saved or not)'}. They are audited but not
            stored as executions.
          </Text>
        </Stack>
      </Grid.Col>

      <Grid.Col span={{ base: 12, md: 6 }}>
        {execute.error && !(execute.error instanceof ApiError && Array.isArray(execute.error.problem.issues)) && (
          <Alert color="red" mb="xs" p="xs">
            {errorMessage(execute.error)}
          </Alert>
        )}
        {execute.error instanceof ApiError && Array.isArray(execute.error.problem.issues) && !trace && (
          <Alert color="red" mb="xs" p="xs">
            {execute.error.message} See Problems.
          </Alert>
        )}
        {!trace && !execute.error && (
          <Text size="sm" c="dimmed">
            Run the workflow to see each step here. Set breakpoints in an activity's properties.
          </Text>
        )}
        {trace && (
          <Stack gap="xs">
            <Group gap="xs">
              <Badge color={statusColors[trace.status]}>{trace.status}</Badge>
              <Text size="xs" c="dimmed">
                {many(trace.steps.length, 'step')} · {trace.durationMillis} ms
              </Text>
              {trace.pausedAt && (
                <Text size="xs">
                  Paused before <b>{trace.steps.at(-1)?.label}</b> (breakpoint hit {trace.pausedAt.breakpointHit})
                </Text>
              )}
            </Group>
            {trace.error && (
              <Alert color="red" p="xs">
                <Text size="xs">
                  <b>{trace.error.code}</b>: {trace.error.message}
                </Text>
              </Alert>
            )}
            <ScrollArea h={170} type="auto">
              <Table highlightOnHover verticalSpacing={2} fz="xs" stickyHeader>
                <Table.Thead>
                  <Table.Tr>
                    <Table.Th>#</Table.Th>
                    <Table.Th>Activity</Table.Th>
                    <Table.Th>Status</Table.Th>
                    <Table.Th>Detail</Table.Th>
                  </Table.Tr>
                </Table.Thead>
                <Table.Tbody>
                  {trace.steps.map((s, index) => (
                    <Table.Tr
                      key={index}
                      bg={selectedStep === index ? 'var(--mantine-color-blue-light)' : undefined}
                      style={{ cursor: 'pointer' }}
                      onClick={() => {
                        setSelectedStep(index)
                        if (s.depth === 0) onSelectNode(s.nodeId)
                      }}
                    >
                      <Table.Td>{s.sequence}</Table.Td>
                      <Table.Td style={{ paddingLeft: 8 + s.depth * 16 }}>
                        {s.label}
                        {s.depth > 0 && (
                          <Text span size="xs" c="dimmed">
                            {' '}
                            ({s.workflow})
                          </Text>
                        )}
                        {s.context && (
                          <Text span size="xs" c="dimmed">
                            {' '}
                            · {s.context}
                          </Text>
                        )}
                      </Table.Td>
                      <Table.Td>
                        <Badge size="xs" variant="light" color={statusColors[s.status]}>
                          {s.status.toLowerCase()}
                        </Badge>
                      </Table.Td>
                      <Table.Td>
                        <Text size="xs" truncate="end" maw={260} title={s.error ? `${s.error.code}: ${s.error.message}` : undefined}>
                          {s.error ? `${s.error.code}: ${s.error.message}` : (s.detail ?? (s.port && s.port !== 'next' ? `→ ${s.port}` : ''))}
                        </Text>
                      </Table.Td>
                    </Table.Tr>
                  ))}
                </Table.Tbody>
              </Table>
            </ScrollArea>
          </Stack>
        )}
      </Grid.Col>

      <Grid.Col span={{ base: 12, md: 3 }}>
        <Stack gap="xs">
          {step ? (
            <>
              <Text size="xs" fw={600}>
                Variables after step {step.sequence}
                {step.status === 'PAUSED' ? ' (paused before it)' : ''}
              </Text>
              <ScrollArea h={110} type="auto">
                {Object.keys(step.variables).length === 0 ? (
                  <Text size="xs" c="dimmed">
                    None
                  </Text>
                ) : (
                  <Table verticalSpacing={1} fz="xs">
                    <Table.Tbody>
                      {Object.entries(step.variables).map(([name, value]) => (
                        <Table.Tr key={name}>
                          <Table.Td>{name}</Table.Td>
                          <Table.Td>
                            <Code fz="xs">{formatValue(value)}</Code>
                          </Table.Td>
                        </Table.Tr>
                      ))}
                    </Table.Tbody>
                  </Table>
                )}
              </ScrollArea>
            </>
          ) : (
            trace?.status === 'COMPLETED' && (
              <>
                <Text size="xs" fw={600}>
                  Outputs
                </Text>
                <Code block fz="xs">
                  {JSON.stringify(trace.outputs, null, 2)}
                </Code>
              </>
            )
          )}
          {trace && trace.logs.length > 0 && (
            <>
              <Text size="xs" fw={600}>
                Log
              </Text>
              <ScrollArea h={70} type="auto">
                {trace.logs.map((l) => (
                  <Text key={l.sequence} size="xs" ff="monospace" c={l.level === 'ERROR' ? 'red' : l.level === 'WARN' ? 'orange' : undefined}>
                    [{l.level}] {l.message}
                  </Text>
                ))}
              </ScrollArea>
            </>
          )}
        </Stack>
      </Grid.Col>
    </Grid>
  )
}
