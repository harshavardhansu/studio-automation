import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { useApi } from '../api/client'
import { tenantApi } from '../api/hooks'
import type { AutomationVersion } from '../api/types'
import { parseInput } from '../studio/model'
import type { Argument } from '../studio/types'

/** The versions of an automation that can run, the newest first, and the arguments of one of them. */
export function useVersions(tenantId: string, automationId: string | null, versionNumber: number | null) {
  const api = useApi()
  const key = ['tenant', tenantId, 'automations', automationId, 'versions']
  const path = tenantApi(tenantId, `/automations/${automationId}/versions`)
  const versions = useQuery({ queryKey: key, queryFn: () => api.get<AutomationVersion[]>(path), enabled: !!automationId })
  const usable = (versions.data ?? []).filter((v) => v.status === 'PUBLISHED' && v.definitionHash).sort((a, b) => b.versionNumber - a.versionNumber)
  const chosen = versionNumber ?? usable[0]?.versionNumber ?? null
  const id = versions.data?.find((v) => v.versionNumber === chosen)?.id
  const version = useQuery({
    queryKey: [...key, id],
    queryFn: () => api.get<{ definition: { arguments?: Argument[] } | null }>(`${path}/${id}`),
    enabled: !!id,
  })
  return {
    usable,
    none: versions.data !== undefined && usable.length === 0,
    /** The chosen version, or the newest one. */
    versionNumber: chosen,
    args: version.data && (version.data.definition?.arguments ?? []),
  }
}

export type Entries = Record<string, string>
type Reading = {
  inputs: Record<string, unknown>
  /** What is wrong with an entry, by the name of the input. */
  wrong: Record<string, string>
  /** Needed, but left empty. */
  missing: string[]
}

/** Reads what people typed. What they left empty is not sent, so that the workflow uses its own default. */
export function readEntries(args: Argument[], entries: Entries): Reading {
  const reading: Reading = { inputs: {}, wrong: {}, missing: [] }
  for (const a of args) {
    const { value, error } = parseInput(entries[a.name] ?? '', a)
    if (error) reading.wrong[a.name] = error
    else if (value !== undefined) reading.inputs[a.name] = value
    else if (needed(a)) reading.missing.push(a.name)
  }
  return reading
}

/** Without an entry, the workflow cannot run. */
export const needed = (a: Argument) => a.required && (a.defaultValue === undefined || a.defaultValue === null)
export const asText = (value: unknown) => (typeof value === 'string' ? value : JSON.stringify(value))

function readJson(text: string): { inputs: Record<string, unknown> | null; error: string | null } {
  try {
    const value: unknown = JSON.parse(text || '{}')
    if (value === null || typeof value !== 'object' || Array.isArray(value)) return { inputs: null, error: 'Inputs must be a JSON object.' }
    return { inputs: value as Record<string, unknown>, error: null }
  } catch {
    return { inputs: null, error: 'Inputs are not valid JSON.' }
  }
}

export const toEntries = (inputs: Record<string, unknown>): Entries => Object.fromEntries(Object.entries(inputs).map(([name, value]) => [name, asText(value)]))

/**
 * The inputs of a workflow while somebody fills them in: in fields, or as JSON. `given`: an input that gets its value
 * from somewhere else.
 */
export function useInputs(args: Argument[], given: string | null = null, initial: Record<string, unknown> = {}) {
  const wanted = args.filter((a) => a.direction === 'IN' && a.name !== given)
  const [entries, setEntries] = useState<Entries>(() => toEntries(initial))
  const [json, setJson] = useState<string | null>(null)
  const [asked, setAsked] = useState(false)
  const read = readEntries(wanted, entries)
  const written = readJson(json ?? '{}')
  const wrong = json === null ? Object.keys(read.wrong).length > 0 : written.error !== null
  return {
    wanted,
    entries,
    setEntries,
    json,
    setJson,
    read,
    written,
    asked,
    /** Something was typed that cannot be used. */
    wrong,
    /** The inputs to send; null when something is missing. Then the fields say what. */
    collect(): Record<string, unknown> | null {
      setAsked(true)
      if (json !== null) return written.inputs
      return wrong || read.missing.length > 0 ? null : read.inputs
    },
  }
}
