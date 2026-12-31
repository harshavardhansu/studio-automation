import { notifications } from '@mantine/notifications'
import { useMutation, useQueryClient, type QueryKey } from '@tanstack/react-query'
import { useCallback, useRef } from 'react'
import { errorMessage } from '../api/client'
import type { Criticality, Lifecycle } from '../api/types'

export function formatDateTime(value: string | null | undefined): string {
  if (!value) return '—'
  return new Date(value).toLocaleString()
}

/** "1 task", "2 tasks" */
export const many = (n: number, one: string, more = `${one}s`) => `${n} ${n === 1 ? one : more}`

/** A value from a document for display. */
export function shown(value: unknown): string {
  return value === null || value === undefined || value === '' ? '—' : String(value)
}

const files = new WeakMap<object, number>()
let lastFile = 0

/** Tells whether two actions are the same. JSON does not show what is in a file, so each file counts as itself. */
function sameness(variables: unknown): unknown {
  const show = (_: string, value: unknown) => {
    if (!(value instanceof Blob) && !(value instanceof FormData)) return value
    if (!files.has(value)) files.set(value, ++lastFile)
    return `file ${files.get(value)}`
  }
  try {
    return JSON.stringify([variables], show)
  } catch {
    return variables
  }
}

/**
 * A mutation that reports failures as notifications (with the server's problem detail) and
 * invalidates the given queries after success so the screen shows persisted state. A double click does it once.
 */
export function useActionMutation<TVariables, TResult>(options: {
  action: (variables: TVariables) => Promise<TResult>
  invalidate: QueryKey[]
  successMessage?: string | ((result: TResult) => string)
  onSuccess?: (result: TResult) => void
}) {
  const queryClient = useQueryClient()
  const running = useRef(new Set<unknown>())
  const { mutate, mutateAsync: _, ...mutation } = useMutation({
    mutationFn: async (variables: TVariables) => {
      try {
        return await options.action(variables)
      } finally {
        running.current.delete(sameness(variables))
      }
    },
    onSuccess: async (result) => {
      await Promise.all(options.invalidate.map((queryKey) => queryClient.invalidateQueries({ queryKey })))
      if (options.successMessage) {
        const message = typeof options.successMessage === 'function' ? options.successMessage(result) : options.successMessage
        notifications.show({ color: 'green', message })
      }
      options.onSuccess?.(result)
    },
    onError: (error) => {
      // While a window is open, on the left: on the right the message would cover the window's buttons.
      const position = document.querySelector('[role="dialog"]') ? 'bottom-left' : 'bottom-right'
      notifications.show({ color: 'red', title: 'Action failed', message: errorMessage(error), autoClose: 8000, position })
    },
  })
  const once = useCallback(
    (variables: TVariables) => {
      const action = sameness(variables)
      if (running.current.has(action)) return
      running.current.add(action)
      mutate(variables)
    },
    [mutate],
  )
  return { ...mutation, mutate: once }
}

export type AutomationFormValues = {
  name: string
  description: string
  businessProcess: string
  criticality: Criticality
  ownerUserId: string | null
  tags: string[]
  status: Lifecycle
}

export const emptyAutomation: AutomationFormValues = {
  name: '',
  description: '',
  businessProcess: '',
  criticality: 'MEDIUM',
  ownerUserId: null,
  tags: [],
  status: 'ACTIVE',
}
