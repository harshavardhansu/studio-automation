import { sameDefinition } from './model'
import type { Draft, WorkflowDefinition } from './types'

/** Work in the Studio that is not saved yet. */
export type Unsaved = {
  definition: WorkflowDefinition
  /** The saved draft it started from. */
  draftVersion: number | null
  /** The entry in the history of this tab in which it was made. */
  entry: string
}

const PREFIX = 'studio.unsaved:'
const keyOf = (userId: string, automationId: string) => `${PREFIX}${userId}:${automationId}`

/**
 * Keeps it in this tab beyond a reload and a new sign-in, for this person only. Returns whether that worked: the storage
 * of the browser can be full or forbidden.
 */
export function keep(userId: string, automationId: string, work: Unsaved): boolean {
  try {
    sessionStorage.setItem(keyOf(userId, automationId), JSON.stringify(work))
    return true
  } catch {
    // What was kept before is not the newest state any more.
    forget(userId, automationId)
    return false
  }
}

export function forget(userId: string, automationId: string) {
  try {
    sessionStorage.removeItem(keyOf(userId, automationId))
  } catch {
    // There is no storage, so there is nothing to forget.
  }
}

/** At a sign-out: nothing may stay for the next person in this tab. */
export function forgetAll() {
  try {
    for (const key of Object.keys(sessionStorage)) if (key.startsWith(PREFIX)) sessionStorage.removeItem(key)
  } catch {
    // As above.
  }
}

function kept(userId: string, automationId: string): Unsaved | null {
  try {
    return JSON.parse(sessionStorage.getItem(keyOf(userId, automationId)) ?? 'null') as Unsaved | null
  } catch {
    return null
  }
}

/**
 * What the Studio goes on with, if something was kept. {loaded}: another workflow was loaded into the draft in the history
 * entry {entry}; it takes the place of what was kept before that. {outdated}: somebody saved the draft meanwhile.
 */
export function toGoOnWith(
  userId: string,
  automationId: string,
  { draft, entry, loaded }: { draft: Pick<Draft, 'definition' | 'version'>; entry: string; loaded: boolean },
): { definition: WorkflowDefinition; outdated: boolean } | null {
  const work = kept(userId, automationId)
  if (!work || work.definition?.schemaVersion !== draft.definition.schemaVersion || (loaded && work.entry !== entry)) return null
  return sameDefinition(work.definition, draft.definition) ? null : { definition: work.definition, outdated: work.draftVersion !== draft.version }
}
