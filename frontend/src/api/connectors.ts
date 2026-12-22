import type { Connector } from './types'

/** Settings as the server expects them: without the ones left empty. */
export function cleanConfig(config: Record<string, unknown>): Record<string, unknown> {
  return Object.fromEntries(Object.entries(config).filter(([, v]) => v !== '' && v !== null && v !== undefined))
}

export function missingSettings(connector: Connector | undefined, config: Record<string, unknown>): string[] {
  const clean = cleanConfig(config)
  return (connector?.config ?? []).filter((p) => p.required && p.default === undefined && !(p.name in clean)).map((p) => p.label)
}
