import { notifications } from '@mantine/notifications'
import { useMutation, useQueryClient, type QueryKey } from '@tanstack/react-query'
import { errorMessage } from '../api/client'
import type { Criticality, Lifecycle } from '../api/types'

export function formatDateTime(value: string | null | undefined): string {
  if (!value) return '—'
  return new Date(value).toLocaleString()
}

/** A value from a document for display. */
export function shown(value: unknown): string {
  return value === null || value === undefined || value === '' ? '—' : String(value)
}

/**
 * A mutation that reports failures as notifications (with the server's problem detail) and
 * invalidates the given queries after success so the screen shows persisted state.
 */
export function useActionMutation<TVariables, TResult>(options: {
  action: (variables: TVariables) => Promise<TResult>
  invalidate: QueryKey[]
  successMessage?: string | ((result: TResult) => string)
  onSuccess?: (result: TResult) => void
}) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: options.action,
    onSuccess: async (result) => {
      await Promise.all(options.invalidate.map((queryKey) => queryClient.invalidateQueries({ queryKey })))
      if (options.successMessage) {
        const message = typeof options.successMessage === 'function' ? options.successMessage(result) : options.successMessage
        notifications.show({ color: 'green', message })
      }
      options.onSuccess?.(result)
    },
    onError: (error) => {
      notifications.show({ color: 'red', title: 'Action failed', message: errorMessage(error), autoClose: 8000 })
    },
  })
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
