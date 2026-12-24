import type { Execution, ExecutionStatus } from '../api/types'

export const EXECUTION_STATUSES: ExecutionStatus[] = [
  'QUEUED',
  'DISPATCHED',
  'RUNNING',
  'WAITING_FOR_APPROVAL',
  'RETRYING',
  'SUCCEEDED',
  'FAILED',
  'CANCELLED',
  'TIMED_OUT',
  'NEEDS_REVIEW',
]

const TRIGGER_LABELS: Record<Execution['triggerType'], string> = {
  MANUAL: 'Manual',
  RERUN: 'Re-run',
  SCHEDULE: 'Schedule',
  QUEUE: 'Queue item',
  AUTOMATION_COMPLETED: 'Completion trigger',
  ALERT: 'Alert',
}

export function formatDuration(ms: number | null | undefined): string {
  if (ms === null || ms === undefined) return '—'
  if (ms < 1000) return `${ms} ms`
  const s = Math.round(ms / 1000)
  if (s < 60) return `${s} s`
  const m = Math.floor(s / 60)
  if (m < 60) return `${m} min ${s % 60} s`
  return `${Math.floor(m / 60)} h ${m % 60} min`
}

export function triggerLabel(e: Execution): string {
  return TRIGGER_LABELS[e.triggerType] ?? e.triggerType
}

