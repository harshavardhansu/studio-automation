/** Releases, rules for environments, access reviews and retention (ADR-0017). */

export type ReleaseStatus = 'REQUESTED' | 'ACTIVE' | 'REPLACED' | 'REJECTED' | 'CANCELLED' | 'WITHDRAWN'
export type ReleaseAction = 'APPROVE' | 'REJECT' | 'CANCEL' | 'WITHDRAW' | 'ROLL_BACK'

export type Release = {
  id: string
  workspaceId: string
  automationId: string
  automationName: string
  versionNumber: number
  changeNotes: string
  environmentId: string
  environmentName: string
  status: ReleaseStatus
  notes: string
  moveTriggers: boolean
  moved: { kind: 'trigger' | 'queue'; id: string; name: string; fromVersion: number }[]
  approvalsRequired: number
  decisions: { user: string; approved: boolean; comment: string; decidedAt: string }[]
  replacesId: string | null
  replacesVersion: number | null
  requestedBy: string
  publishedBy: string
  requestedAt: string
  activatedAt: string | null
  endedAt: string | null
  endedBy: string | null
  endReason: string
  allowedActions: ReleaseAction[]
}

export type ReleaseDetail = {
  release: Release
  includes: { automationId: string; name: string; versionNumber: number }[]
  approvers: string[]
}

export type ExecutionPolicy = { environmentRequired: boolean; version: number }

export type AccessReview = {
  id: string
  name: string
  status: 'OPEN' | 'COMPLETED' | 'CANCELLED'
  dueAt: string
  createdBy: string
  createdAt: string
  completedBy: string | null
  completedAt: string | null
  items: number
  undecided: number
  toRemove: number
}

export type AccessReviewItem = {
  id: string
  subject: string
  isGroup: boolean
  roleName: string
  workspaceName: string | null
  memberCount: number
  assignedAt: string
  lastSignInAt: string | null
  hints: string[]
  decision: 'KEEP' | 'REVOKE' | null
  comment: string
  decidedBy: string | null
  decidedAt: string | null
  result: string | null
  own: boolean
}

export type AccessReviewDetail = { review: AccessReview; items: AccessReviewItem[] }

export type RetentionRules = {
  evidenceDays: number | null
  executionDays: number | null
  documentDays: number | null
  notificationDays: number | null
  version: number
}

export type Retention = {
  rules: RetentionRules
  runs: { finishedAt: string; deleted: Record<string, number> }[]
  holds: { executionId: string; automationName: string; createdAt: string; reason: string }[]
}
