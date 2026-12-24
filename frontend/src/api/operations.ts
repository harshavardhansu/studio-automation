/** Alerts, service levels and the state of the platform (ADR-0018). */

export type Severity = 'INFO' | 'WARNING' | 'CRITICAL'

export type AlertKind = {
  code: string
  label: string
  description: string
  severity: Severity
  minutesLabel: string | null
  minutes: number | null
  thresholdLabel: string | null
  threshold: number | null
  /** A rule can be limited to a workspace or an automation. */
  narrow: boolean
  /** A person has to close the alert. */
  lasting: boolean
}

export type AlertAction = { automationId: string; versionNumber: number; environmentId: string | null; argument: string }

export type AlertRuleInput = {
  name: string
  kind: string
  workspaceId: string | null
  automationId: string | null
  minutes: number | null
  threshold: number | null
  severity: Severity
  recipientRoleIds: string[]
  enabled: boolean
  action: AlertAction | null
}

export type AlertRule = AlertRuleInput & {
  id: string
  kindLabel: string
  automationName: string | null
  owner: string
  openAlerts: number
  lastCheckedAt: string | null
  lastError: string | null
  version: number
}

export type Alert = {
  id: string
  ruleId: string
  ruleName: string
  kind: string
  subjectType: string
  subjectId: string
  subjectName: string
  severity: Severity
  message: string
  status: 'OPEN' | 'ACKNOWLEDGED' | 'RESOLVED'
  openedAt: string
  seenAt: string
  acknowledgedBy: string | null
  acknowledgedAt: string | null
  comment: string
  resolvedBy: string | null
  resolvedAt: string | null
  /** ``{"executionId": …}``, or why no automation was started. */
  actionResult: string | null
  allowedActions: ('ACKNOWLEDGE' | 'CLOSE')[]
}

export type AlertSummary = { open: number; critical: number; acknowledged: number }

export type ServiceLevelInput = {
  automationId: string
  environmentId: string | null
  maxMinutes: number
  targetPercent: number
  dueTime: string | null
  dueWeekdays: number[]
  timeZone: string
}

export type ServiceLevel = ServiceLevelInput & {
  id: string
  workspaceId: string
  automationName: string
  environmentName: string | null
  counted: number
  onTime: number
  updatedBy: string
  updatedAt: string
  version: number
}

export type SystemStatus = {
  version: string
  schemaVersion: string
  database: string
  databaseBytes: number
  connections: Record<string, number>
  nodes: { host: string; startedAt: string; heartbeatAt: string; stoppedAt: string | null; alive: boolean }[]
  overdue: number
  oldestOverdueSeconds: number
  failing: { kind: string; tenant: string; subjectId: string; attempts: number; lastError: string; dueAt: string }[]
  secretStore: string
  tracing: boolean
}

/** Where to look at what an alert is about. */
export function subjectLink(tenantId: string, alert: Pick<Alert, 'subjectType' | 'subjectId'>): string | null {
  const id = alert.subjectId
  const paths: Record<string, string> = {
    execution: `executions/${id}`, automation: `automations/${id}`, queue: `queues/${id}`, worker: `workers/${id}`,
    connection: 'connections', capability: 'workers', user: `audit?q=${encodeURIComponent(id)}&security=true`, audit: 'audit',
    service_level: 'monitoring?tab=levels',
  }
  return paths[alert.subjectType] ? `/t/${tenantId}/${paths[alert.subjectType]}` : null
}
