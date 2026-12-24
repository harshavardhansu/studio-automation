/** Templates, signed packages and publishers (ADR-0019). */

export type PackageSummary = {
  packageId: string
  version: string
  versions: string[]
  name: string
  summary: string
  publisher: string
  license: string
  /** null: comes with the platform. */
  fingerprint: string | null
  workflows: number
  installations: number
}

export type NeedKind = 'CONNECTION' | 'CREDENTIAL' | 'SETTING' | 'DOCUMENT_TYPE' | 'APPLICATION' | 'ROLE'
export type Need = { kind: NeedKind; name: string; detail: string }

export type PackageDetail = {
  package: PackageSummary
  readme: string
  workflows: { key: string; name: string; description: string; calls: string[] }[]
  needs: Need[]
  effects: string[]
  problems: string[]
}

export type InstalledItem = {
  key: string
  automationId: string
  automationName: string
  publishedVersion: number | null
  changed: boolean
  errors: string[]
}

export type Installation = {
  id: string
  packageId: string
  version: string
  newest: string
  name: string
  prefix: string
  projectId: string
  workspaceId: string
  installedBy: string
  installedAt: string
  updatedAt: string
  items: InstalledItem[]
}

export type Publisher = { id: string; name: string; fingerprint: string; addedBy: string; addedAt: string }

/** What the installation asks for by name, and how the server calls that group. */
export const NAMED: Partial<Record<NeedKind, 'connections' | 'credentials' | 'settings'>> = {
  CONNECTION: 'connections',
  CREDENTIAL: 'credentials',
  SETTING: 'settings',
}

export const NEEDS: Record<NeedKind, string> = {
  CONNECTION: 'Connection',
  CREDENTIAL: 'Credential',
  SETTING: 'Configuration entry',
  DOCUMENT_TYPE: 'Document type',
  APPLICATION: 'Windows application',
  ROLE: 'Role that decides',
}

/** The answers of the form as the server expects them: only names that differ from those in the package. */
export function chosenNames(needs: Need[], chosen: Record<string, string>): Record<string, Record<string, string>> {
  const names: Record<string, Record<string, string>> = {}
  for (const need of needs) {
    const group = NAMED[need.kind]
    const name = chosen[`${need.kind}:${need.name}`]?.trim()
    if (group && name && name !== need.name) (names[group] ??= {})[need.name] = name
  }
  return names
}

export const packagePath = (packageId: string, version: string) => `/packages/${packageId}/${version}`
