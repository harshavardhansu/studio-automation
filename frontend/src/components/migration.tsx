import { Badge, Group, Progress, Stack, Text, Tooltip } from '@mantine/core'
import { COMPATIBILITY, RESULTS, type Compatibility, type LineCounts, type LineResult, type MigrationBot } from '../api/migration'

export function CompatibilityBadge({ value }: { value: Compatibility }) {
  return (
    <Badge color={COMPATIBILITY[value].color} variant="light">
      {COMPATIBILITY[value].label}
    </Badge>
  )
}

export function ResultBadge({ value }: { value: LineResult }) {
  return (
    <Badge color={RESULTS[value].color} variant={value === 'LEFT_OUT' ? 'outline' : 'light'}>
      {RESULTS[value].label}
    </Badge>
  )
}

export function RiskBadge({ risk }: { risk: MigrationBot['risk'] }) {
  const color = { LOW: 'green', MEDIUM: 'yellow', HIGH: 'red' }[risk.level]
  return (
    <Tooltip multiline w={320} disabled={risk.reasons.length === 0} label={risk.reasons.join('; ')}>
      <Badge color={color} variant="light" tabIndex={0}>
        {risk.level} risk
      </Badge>
    </Tooltip>
  )
}

/** How the lines of a bot were converted, without those that need no counterpart. */
export function LineBar({ lines }: { lines: LineCounts }) {
  const total = lines.converted + lines.check + lines.open
  const share = (n: number) => (total ? (n / total) * 100 : 0)
  return (
    <Stack gap={2} miw={160}>
      <Progress.Root size="sm" role="img" aria-label={`${lines.converted} converted, ${lines.check} to check, ${lines.open} to be built`}>
        <Progress.Section withAria={false} value={share(lines.converted)} color="green" />
        <Progress.Section withAria={false} value={share(lines.check)} color="yellow" />
        <Progress.Section withAria={false} value={share(lines.open)} color="red" />
      </Progress.Root>
      <Text size="xs" c="dimmed">
        {lines.converted} converted · {lines.check} check · {lines.open} to build
      </Text>
    </Stack>
  )
}

export function TestState({ tests }: { tests: MigrationBot['tests'] }) {
  if (tests.cases === 0) return <Text size="sm" c="dimmed">none</Text>
  const done = tests.agreed > 0 && tests.passed === tests.agreed
  return (
    <Group gap={6} wrap="nowrap">
      <Badge color={done ? 'green' : 'gray'} variant="light">
        {tests.passed} of {tests.agreed}
      </Badge>
      {tests.cases > tests.agreed && (
        <Text size="xs" c="dimmed">
          {tests.cases - tests.agreed} not agreed
        </Text>
      )}
    </Group>
  )
}
