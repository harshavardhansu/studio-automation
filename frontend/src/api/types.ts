// Response and request shapes of the platform API (backend/src/main/java/.../web).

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
