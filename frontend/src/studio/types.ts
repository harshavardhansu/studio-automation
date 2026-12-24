// Workflow definition schema 1.0 and Studio API shapes. The backend (workflow module) is the
// source of truth; these types mirror WorkflowDefinition, ActivityCatalog and WorkflowInterpreter.

export type DataType = 'STRING' | 'INTEGER' | 'NUMBER' | 'BOOLEAN' | 'LIST' | 'OBJECT' | 'ANY'
export const DATA_TYPES: DataType[] = ['STRING', 'INTEGER', 'NUMBER', 'BOOLEAN', 'LIST', 'OBJECT', 'ANY']

export type Argument = {
  name: string
  direction: 'IN' | 'OUT'
  type: DataType
  required: boolean
  defaultValue?: unknown
  constraint?: string
  description?: string
}
export type Variable = { name: string; type: DataType; initialValue?: string; description?: string }
export type Parameter = { name: string; type: DataType; configKey: string; description?: string }
export type Credential = { name: string; description?: string }
export type RetryPolicy = { maxAttempts: number; initialIntervalSeconds: number; backoffCoefficient: number }
export type ErrorPolicy = { timeoutSeconds?: number | null; retry?: RetryPolicy | null }

export type WorkflowNode = {
  id: string
  type: string
  label?: string
  config?: Record<string, unknown>
  errorPolicy?: ErrorPolicy | null
}
export type Connection = { source: string; sourcePort: string; target: string }
export type Position = { x: number; y: number }

export type WorkflowDefinition = {
  schemaVersion: string
  description?: string
  arguments?: Argument[]
  variables?: Variable[]
  parameters?: Parameter[]
  credentials?: Credential[]
  settings?: { timeoutSeconds?: number | null }
  permissions?: { runnerRoleIds?: string[] }
  nodes: WorkflowNode[]
  connections?: Connection[]
  layout?: Record<string, Position>
}

export type FieldKind =
  | 'EXPRESSION'
  | 'TEXT'
  | 'MULTILINE_TEXT'
  | 'IDENTIFIER'
  | 'VARIABLE_REF'
  | 'INTEGER'
  | 'SELECT'
  | 'DATA_TYPE'
  | 'ASSIGNMENTS'
  | 'OUTPUT_MAPPINGS'
  | 'CASES'
  | 'HEADERS'
  | 'AUTOMATION_REF'
  | 'INPUT_MAPPINGS'
  | 'RESULT_MAPPINGS'
  | 'ROLE_REF'
  | 'CREDENTIAL_REF'
  | 'BROWSER_STEPS'
  | 'DESKTOP_STEPS'
  | 'CONNECTOR_REF'
  | 'OPERATION_REF'
  | 'CONNECTION_REF'
  | 'AI_CONNECTION_REF'
  | 'DOCUMENT_TYPE_REF'
  | 'AGENT_TOOLS'
  | 'AGENT_ANSWER'

export type PortSpec = { name: string; label: string; kind: 'FLOW' | 'REGION' }
export type FieldSpec = {
  name: string
  label: string
  kind: FieldKind
  required: boolean
  expectedType: DataType | null
  options: string[] | null
  defaultValue: unknown
  help: string | null
}
export type ActivitySpec = {
  type: string
  label: string
  category: string
  description: string
  ports: PortSpec[]
  dynamicPorts: 'cases' | 'branches' | null
  fields: FieldSpec[]
  runtime: 'EXECUTABLE' | 'DESIGN_ONLY'
  runtimeNote: string | null
  supportsRetry: boolean
  supportsTimeout: boolean
}
export type Catalog = {
  schemaVersion: string
  activities: ActivitySpec[]
  dataTypes: DataType[]
  limits: Record<string, number>
}

export type ValidationIssue = {
  severity: 'ERROR' | 'WARNING'
  code: string
  message: string
  nodeId: string | null
  field: string | null
}

export type Draft = {
  automationId: string
  saved: boolean
  basedOn: string | null
  definition: WorkflowDefinition
  definitionHash: string
  version: number | null
  updatedAt: string | null
  updatedByEmail: string | null
  latestVersion: number | null
  latestVersionHash: string | null
  issues: ValidationIssue[]
}

export type VersionDetail = {
  version: import('../api/types').AutomationVersion
  definition: WorkflowDefinition | null
  issues: ValidationIssue[]
}

/** Why a run or an activity failed (WorkflowInterpreter.Failure). */
export type Failure = { code: string; message: string; nodeId: string | null }

export type StepStatus = 'COMPLETED' | 'FAILED' | 'SKIPPED' | 'PAUSED' | 'RUNNING'
export type Step = {
  sequence: number
  depth: number
  workflow: string
  nodeId: string
  nodeType: string
  label: string
  status: StepStatus
  context: string | null
  port: string | null
  detail: string | null
  variables: Record<string, unknown>
  error: Failure | null
  durationMicros: number
}
export type Trace = {
  status: 'COMPLETED' | 'FAILED' | 'PAUSED'
  /** Null unless the run completed. */
  outputs: Record<string, unknown> | null
  error: Failure | null
  pausedAt: { nodeId: string; breakpointHit: number } | null
  steps: Step[]
  logs: { sequence: number; depth: number; nodeId: string; level: string; message: string }[]
  durationMillis: number
}
export type DebugRun = { definitionHash: string; trace: Trace }

export type DiffChange = {
  kind: 'ADDED' | 'REMOVED' | 'CHANGED'
  area: string
  key: string
  label: string
  fields: { field: string; from: string | null; to: string | null }[]
}
export type Comparison = {
  from: string
  fromLabel: string
  to: string
  toLabel: string
  result: { changes: DiffChange[]; layoutChanged: boolean; fromHash: string; toHash: string }
}
