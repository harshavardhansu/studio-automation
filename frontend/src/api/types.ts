// Response and request shapes of the platform API (the web.py files in backend-py/studio).

export type Page<T> = { items: T[]; page: number; size: number; totalItems: number }

export type Lifecycle = 'ACTIVE' | 'ARCHIVED'
export type Criticality = 'LOW' | 'MEDIUM' | 'HIGH' | 'CRITICAL'
export type EnvironmentType = 'DEVELOPMENT' | 'TEST' | 'STAGING' | 'PRODUCTION'

export type TenantSummary = { id: string; name: string; slug: string; status: string; organizationName: string }

export type Me = {
  id: string
  email: string
  displayName: string
  platformAdmin: boolean
  lastSignInAt: string | null
  tenants: TenantSummary[]
}

export type Access = { tenantId: string; tenantWide: string[]; workspaces: Record<string, string[]> }

export type Dashboard = {
  workspaces: number | null
  projects: number | null
  automations: {
    total: number
    active: number
    archived: number
    byCriticality: Record<Criticality, number>
    publishedVersions: number
  } | null
  environments: number | null
  members: number | null
  executions: { available: boolean; note: string }
}

export type Workspace = {
  id: string
  name: string
  description: string
  status: Lifecycle
  projectCount: number
  automationCount: number
  createdAt: string
  updatedAt: string
  version: number
}

export type Project = {
  id: string
  workspaceId: string
  name: string
  description: string
  status: Lifecycle
  automationCount: number
  createdAt: string
  updatedAt: string
  version: number
}

export type Environment = {
  id: string
  name: string
  type: EnvironmentType
  description: string
  status: Lifecycle
  createdAt: string
  updatedAt: string
  version: number
}

export type Automation = {
  id: string
  workspaceId: string
  workspaceName: string
  projectId: string
  projectName: string
  name: string
  description: string
  businessProcess: string
  criticality: Criticality
  ownerUserId: string | null
  ownerEmail: string | null
  tags: string[]
  status: Lifecycle
  latestVersion: number | null
  createdAt: string
  updatedAt: string
  version: number
}

export type AutomationVersion = {
  id: string
  automationId: string
  versionNumber: number
  status: 'DRAFT' | 'PUBLISHED' | 'RETIRED'
  changeNotes: string
  schemaVersion: string | null
  /** Null for versions registered before workflow definitions existed. */
  definitionHash: string | null
  createdBy: string
  createdByEmail: string
  createdAt: string
  updatedAt: string
}

export type Member = {
  userId: string
  email: string
  displayName: string
  userStatus: 'PENDING' | 'ACTIVE' | 'DISABLED'
  membershipStatus: 'ACTIVE' | 'DISABLED'
  lastSignInAt: string | null
  memberSince: string
}

export type Group = { id: string; name: string; description: string; memberCount: number; createdAt: string }
export type GroupMember = { userId: string; email: string; displayName: string }
export type PermissionInfo = { code: string; description: string; workspaceScoped: boolean }
export type Role = { id: string; name: string; description: string; system: boolean; permissions: string[]; version: number }

export type RoleAssignment = {
  id: string
  roleId: string
  roleName: string
  userId: string | null
  userEmail: string | null
  groupId: string | null
  groupName: string | null
  workspaceId: string | null
  createdAt: string
}

export type AuditEvent = {
  id: string
  sequence: number
  occurredAt: string
  actorUserId: string | null
  actorLabel: string
  action: string
  resourceType: string
  resourceId: string | null
  outcome: 'SUCCESS' | 'DENIED' | 'FAILURE'
  details: Record<string, unknown>
  clientIp: string | null
  hash: string
}

export type AuditVerification = { valid: boolean; eventsChecked: number; firstInvalidSeq: number | null; problem: string | null }

export type ConfigurationEntry = {
  id: string
  key: string
  environmentId: string | null
  value: unknown
  description: string
  updatedAt: string
  updatedByEmail: string
  version: number
}

export type Notification = {
  id: string
  category: string
  severity: 'INFO' | 'WARNING' | 'CRITICAL'
  title: string
  body: string
  resourceType: string | null
  resourceId: string | null
  createdAt: string
  readAt: string | null
}

export type Organization = { id: string; name: string; slug: string; status: string; createdAt: string; tenantCount: number }

export type PlatformTenant = {
  id: string
  organizationId: string
  organizationName: string
  name: string
  slug: string
  status: 'ACTIVE' | 'SUSPENDED'
  createdAt: string
  memberCount: number
  version: number
}

// ---------------------------------------------------------------------------------------------
// Orchestration (Phase 3)
// ---------------------------------------------------------------------------------------------

export type ExecutionStatus =
  | 'CREATED'
  | 'VALIDATING'
  | 'QUEUED'
  | 'DISPATCHED'
  | 'RUNNING'
  | 'WAITING_FOR_APPROVAL'
  | 'RETRYING'
  | 'COMPENSATING'
  | 'SUCCEEDED'
  | 'FAILED'
  | 'CANCELLED'
  | 'TIMED_OUT'
  | 'UNKNOWN'
  | 'NEEDS_REVIEW'

export type ExecutionError = { code: string; message: string; nodeId?: string; problems?: string[] }

export type Execution = {
  id: string
  workspaceId: string
  automationId: string
  automationName: string
  versionNumber: number
  environmentId: string | null
  environmentName: string | null
  status: ExecutionStatus
  triggerType: 'MANUAL' | 'RERUN' | 'SCHEDULE' | 'QUEUE' | 'AUTOMATION_COMPLETED'
  triggerId: string | null
  workItemId: string | null
  rerunOf: string | null
  chainDepth: number
  priority: number
  paused: boolean
  inputs: Record<string, unknown>
  outputs: Record<string, unknown> | null
  error: ExecutionError | null
  runAsUserId: string | null
  createdBy: string | null
  createdAt: string
  queuedAt: string | null
  startedAt: string | null
  endedAt: string | null
  deadlineAt: string | null
  updatedAt: string
  replays: number
  durationMillis: number | null
  allowedActions: ('CANCEL' | 'PAUSE' | 'RESUME' | 'RERUN')[]
}

export type ExecutionTransition = { fromStatus: string | null; toStatus: string; reason: string; actor: string; occurredAt: string }

export type ExecutionWait = {
  id: string
  key: string
  kind: 'TIMER' | 'APPROVAL' | 'DEADLINE'
  nodeId: string
  label: string
  status: 'PENDING' | 'RESOLVED' | 'CANCELLED'
  dueAt: string | null
  request: Record<string, unknown>
  resolution: Record<string, unknown> | null
  createdAt: string
  resolvedAt: string | null
}

export type ExecutionDetail = { execution: Execution; transitions: ExecutionTransition[]; waits: ExecutionWait[] }

export type ExecutionStep = {
  seq: number
  key: string
  depth: number
  workflow: string
  nodeId: string
  nodeType: string
  label: string
  status: 'COMPLETED' | 'FAILED' | 'SKIPPED' | 'RUNNING' | 'WAITING'
  context: string
  port: string | null
  detail: string | null
  variables: Record<string, unknown>
  error: ExecutionError | null
  durationMicros: number
  startedAt: string
  updatedAt: string
}

export type ExecutionLog = { seq: number; depth: number; nodeId: string; level: 'INFO' | 'WARN' | 'ERROR'; message: string; loggedAt: string }

export type ExecutionSummary = { active: number; waitingForApproval: number; succeeded24h: number; failed24h: number; needsReview: number }

export type Approval = {
  id: string
  executionId: string
  automationId: string
  automationName: string
  versionNumber: number
  nodeId: string
  title: string
  instructions: string
  assigneeRoleId: string | null
  status: 'PENDING' | 'RESOLVED' | 'CANCELLED'
  requestedAt: string
  dueAt: string | null
  resolution: { decision: string; comment: string; decidedBy: string } | null
  resolvedAt: string | null
}

export type WorkItemStatus = 'NEW' | 'IN_PROGRESS' | 'RETRY_PENDING' | 'SUCCEEDED' | 'FAILED' | 'DEAD_LETTER' | 'CANCELLED'

export type WorkQueue = {
  id: string
  workspaceId: string
  name: string
  description: string
  automationId: string
  automationName: string
  versionNumber: number
  environmentId: string | null
  itemArgument: string
  maxConcurrency: number
  maxAttempts: number
  retryInitialSeconds: number
  retryBackoff: number
  status: 'ACTIVE' | 'PAUSED' | 'ARCHIVED'
  ownerUserId: string
  createdAt: string
  updatedAt: string
  version: number
  counts: Record<WorkItemStatus, number>
}

export type WorkItem = {
  id: string
  queueId: string
  reference: string | null
  payload: unknown
  priority: number
  status: WorkItemStatus
  attempts: number
  nextAttemptAt: string | null
  executionId: string | null
  result: unknown
  lastError: ExecutionError | null
  createdAt: string
  updatedAt: string
  version: number
}

export type WorkItemEvent = {
  event: string
  fromStatus: string | null
  toStatus: string
  executionId: string | null
  detail: string
  actor: string
  occurredAt: string
}

export type Trigger = {
  id: string
  workspaceId: string
  automationId: string
  automationName: string
  versionNumber: number
  environmentId: string | null
  name: string
  kind: 'SCHEDULE' | 'COMPLETION'
  enabled: boolean
  inputs: Record<string, unknown>
  ownerUserId: string
  scheduleType: 'ONCE' | 'CRON' | null
  runAt: string | null
  cron: string | null
  timeZone: string | null
  startAt: string | null
  endAt: string | null
  excludedDates: string[]
  misfirePolicy: 'SKIP' | 'RUN_ONCE'
  nextFireAt: string | null
  lastFiredAt: string | null
  sourceAutomationId: string | null
  sourceAutomationName: string | null
  sourceStatuses: string[]
  upstreamArgument: string | null
  createdAt: string
  updatedAt: string
  version: number
}

export type TriggerEvent = { event: string; fireTime: string | null; executionId: string | null; detail: string; occurredAt: string }

// Digital workforce (ADR-0007)
export type WorkerState = 'PENDING_REGISTRATION' | 'REVOKED' | 'QUARANTINED' | 'OFFLINE' | 'MAINTENANCE' | 'ONLINE'

export type Worker = {
  id: string
  name: string
  description: string
  pool: string
  registration: 'PENDING_REGISTRATION' | 'ACTIVE' | 'REVOKED'
  state: WorkerState
  maintenance: boolean
  quarantined: boolean
  quarantineReason: string | null
  consecutiveFailures: number
  capabilities: string[]
  agentVersion: string | null
  os: string | null
  hostName: string | null
  sessionType: 'ATTENDED' | 'UNATTENDED' | null
  slots: number
  registeredAt: string | null
  heartbeatAt: string | null
  createdAt: string
  updatedAt: string
  version: number
}

export type CreatedWorker = { worker: Worker; registrationKey: string; registrationKeyExpiresAt: string }

export type WorkerEvent = {
  id: string
  event: string
  message: string
  details: Record<string, unknown>
  actor: string
  occurredAt: string
}

export type WorkerTask = {
  id: string
  executionId: string
  nodeId: string
  label: string
  capability: string
  pool: string | null
  status: 'QUEUED' | 'ASSIGNED' | 'RUNNING' | 'SUCCEEDED' | 'FAILED' | 'UNKNOWN' | 'CANCELLED'
  workerId: string | null
  assignments: number
  payload: Record<string, unknown>
  result: Record<string, unknown> | null
  createdAt: string
  assignedAt: string | null
  startedAt: string | null
  finishedAt: string | null
}

export type Evidence = {
  id: string
  workerTaskId: string
  workerId: string
  kind: 'SCREENSHOT' | 'LOG'
  name: string
  contentType: string
  sizeBytes: number
  sha256: string
  createdAt: string
}

export type CredentialType = 'BEARER_TOKEN' | 'API_KEY' | 'BASIC' | 'OAUTH2_SECRET' | 'OAUTH2_CERTIFICATE' | 'SSH_KEY'

/** Metadata only: the server never returns a value. */
export type Credential = {
  id: string
  name: string
  description: string
  type: CredentialType
  headerName: string | null
  tokenUrl: string | null
  scope: string | null
  environmentId: string | null
  environmentName: string | null
  allowedHosts: string[]
  valueVersion: number
  createdAt: string
  updatedAt: string
  rotatedAt: string
  lastUsedAt: string | null
  version: number
}

export type CredentialStore = { configured: boolean; kind: string }

/** A setting of a connection, or an input or output of an operation (ADR-0011). */
export type ConnectorParameter = {
  name: string
  label: string
  type: 'STRING' | 'INTEGER' | 'NUMBER' | 'BOOLEAN' | 'LIST' | 'OBJECT' | 'ANY' | 'HOST'
  required: boolean
  options?: string[]
  default?: string | number
  help?: string
  min?: number
  max?: number
  multiline?: boolean
  /** Fixed text, never an expression. */
  literal?: boolean
}

export type ConnectorOperation = {
  name: string
  label: string
  description: string
  repeatable: boolean
  inputs: ConnectorParameter[]
  outputs: ConnectorParameter[]
}

export type Connector = {
  key: string
  name: string
  version: string
  description: string
  credentialTypes: CredentialType[]
  config: ConnectorParameter[]
  operations: ConnectorOperation[]
  errors: Record<string, string>
}

export type Connection = {
  id: string
  name: string
  description: string
  connector: string
  connectorVersion: number
  environmentId: string | null
  environmentName: string | null
  config: Record<string, unknown>
  credentialId: string | null
  pool: string | null
  operationsPerMinute: number | null
  checkIntervalMinutes: number | null
  enabled: boolean
  health: 'UNKNOWN' | 'OK' | 'FAILED'
  healthMessage: string
  healthAt: string | null
  checking: boolean
  version: number
}

export type ConnectionCheck = {
  id: string
  status: 'QUEUED' | 'RUNNING' | 'OK' | 'FAILED'
  requestedBy: string
  message: string
  durationMs: number | null
  createdAt: string
  finishedAt: string | null
}
