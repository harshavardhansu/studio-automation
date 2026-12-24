/** Types of the migration from Automation Anywhere (ADR-0016). */

export type Compatibility = 'DIRECTLY_SUPPORTED' | 'CONVERTIBLE' | 'REQUIRES_RECONSTRUCTION' | 'REQUIRES_MANUAL_REVIEW' | 'NOT_SUPPORTED'
export type LineResult = 'CONVERTED' | 'CHECK' | 'LEFT_OUT' | 'OPEN'
export type BotStatus = 'IMPORTED' | 'CONVERTED' | 'ACCEPTED' | 'LIVE' | 'ROLLED_BACK' | 'EXCLUDED'

export type CompatibilityEntry = { feature: string; compatibility: Compatibility; target: string; reason: string }
export type LineCounts = { converted: number; check: number; open: number; leftOut: number }
export type FeatureUse = CompatibilityEntry & { title: string; bots: number; lines: LineCounts }

export type MigrationProject = {
  id: string
  workspaceId: string
  targetProjectId: string
  name: string
  description: string
  timeZone: string
  mappings: Record<string, string>
  status: 'ACTIVE' | 'CLOSED'
  createdBy: string
  createdAt: string
  updatedAt: string
  version: number
  bots: number
  byStatus: Partial<Record<BotStatus, number>>
}

export type MigrationBot = {
  id: string
  projectId: string
  batchId: string | null
  path: string
  name: string
  status: BotStatus
  automationId: string | null
  versionNumber: number | null
  acceptedVersion: number | null
  lines: LineCounts
  risk: { level: 'LOW' | 'MEDIUM' | 'HIGH'; reasons: string[] }
  tests: { cases: number; agreed: number; passed: number }
  updatedAt: string
}

export type Need = { key: string; kind: 'CONNECTION' | 'CREDENTIAL' | 'BOT'; name: string; purpose: string; exists: boolean }
export type Batch = { id: string; name: string; plannedFor: string | null; cutoverPlan: string; rollbackPlan: string; bots: number; live: number; version: number }
export type Source = {
  id: string
  fileName: string
  sizeBytes: number
  sha256: string
  otherFiles: { path: string; type: string }[]
  problems: string[]
  createdBy: string
  createdAt: string
}
export type MigrationProjectDetail = { project: MigrationProject; bots: MigrationBot[]; batches: Batch[]; sources: Source[]; needs: Need[] }
export type ImportResult = { added: number; changed: number; unchanged: number; otherFiles: { path: string; type: string }[]; problems: string[] }
export type MigrationEvent = { botId: string | null; event: string; message: string; actor: string; createdAt: string }

export type ReportLine = {
  line: number
  depth: number
  feature: string
  title: string
  compatibility: Compatibility
  result: LineResult
  note: string
  nodeId: string | null
}

export type Inventory = {
  lines: number
  actions: number
  disabled: number
  packages: { name: string; version: string; uses: number }[]
  variables: { name: string; type: string; input: boolean; output: boolean; description: string }[]
  credentials: { locker: string; name: string; attributes: string[] }[]
  calledBots: string[]
  triggers: string[]
  applications: string[]
  servers: string[]
  files: string[]
  databases: string[]
  code: string[]
  secrets: string[]
  tryBlocks: number
  unprotected: number
  settings: Record<string, string>
}

export type MigrationBotDetail = {
  bot: MigrationBot
  sha256: string
  inventory: Inventory
  report: ReportLine[]
  needs: Need[]
  inputs: Record<string, string>
  outputs: Record<string, string>
  openPoints: number | null
  draftErrors: string[]
  changedSinceConversion: boolean
  acceptanceProblems: string[]
}

export type Expected = { status: 'SUCCEEDED' | 'FAILED'; outputs: Record<string, unknown>; contains: Record<string, string>; error: string; maxSeconds: number | null }
export type TestRun = {
  id: string
  caseId: string
  versionNumber: number
  executionId: string
  agreed: boolean
  expected: Expected | null
  outcome: { status: string; outputs: Record<string, unknown>; seconds: number | null; error: string | null } | null
  differences: { what: string; expected: unknown; actual: unknown }[] | null
  passed: boolean | null
  createdBy: string
  createdAt: string
  finishedAt: string | null
}
export type TestCase = {
  id: string
  name: string
  origin: 'ORIGINAL_RUN' | 'SPECIFICATION' | 'GENERATED'
  inputs: Record<string, unknown>
  expected: Expected | null
  active: boolean
  agreedBy: string | null
  agreedAt: string | null
  createdBy: string
  updatedAt: string
  version: number
  lastRun: TestRun | null
}

export const COMPATIBILITY: Record<Compatibility, { label: string; color: string }> = {
  DIRECTLY_SUPPORTED: { label: 'Directly supported', color: 'green' },
  CONVERTIBLE: { label: 'Convertible', color: 'teal' },
  REQUIRES_MANUAL_REVIEW: { label: 'Manual review', color: 'yellow' },
  REQUIRES_RECONSTRUCTION: { label: 'Reconstruction', color: 'orange' },
  NOT_SUPPORTED: { label: 'Not supported', color: 'red' },
}
export const RESULTS: Record<LineResult, { label: string; color: string }> = {
  CONVERTED: { label: 'Converted', color: 'green' },
  CHECK: { label: 'Check', color: 'yellow' },
  OPEN: { label: 'To be built', color: 'red' },
  LEFT_OUT: { label: 'Not needed', color: 'gray' },
}

/** The CSV header for recorded runs of a bot, so nobody has to guess the names of the columns. */
export function recordingTemplate(inputs: Record<string, string>, outputs: Record<string, string>): string {
  const quote = (name: string) => (/[",;\n]/.test(name) ? `"${name.replaceAll('"', '""')}"` : name)
  const columns = ['name', ...Object.keys(inputs).map((n) => `in.${n}`), ...Object.keys(outputs).map((n) => `out.${n}`), 'status', 'error']
  return columns.map(quote).join(',') + '\n'
}
