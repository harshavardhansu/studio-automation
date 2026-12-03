import type { Access } from './types'

/**
 * Client-side view of the user's permissions, used only to hide actions the user cannot perform.
 * The server enforces every permission independently.
 */
export class Permissions {
  private readonly access: Access | undefined

  constructor(access: Access | undefined) {
    this.access = access
  }

  /** Granted tenant-wide, or for the given workspace. */
  can(permission: string, workspaceId?: string): boolean {
    if (!this.access) return false
    if (this.access.tenantWide.includes(permission)) return true
    return workspaceId !== undefined && (this.access.workspaces[workspaceId] ?? []).includes(permission)
  }

  /** Granted tenant-wide or in at least one workspace. */
  canAnywhere(permission: string): boolean {
    if (!this.access) return false
    if (this.access.tenantWide.includes(permission)) return true
    return Object.values(this.access.workspaces).some((codes) => codes.includes(permission))
  }
}
