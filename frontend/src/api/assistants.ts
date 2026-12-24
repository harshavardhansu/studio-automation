import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { useApi } from './client'
import { tenantApi, useAccess } from './hooks'
import type { Connection, Question } from './types'
import { useActionMutation } from '../components/helpers'

/** Asks an assistant and waits for the answer. A worker asks the model, so this takes some seconds. */
export function useAssistant<T>(tenantId: string, assistant: string) {
  const api = useApi()
  const { permissions } = useAccess(tenantId)
  const [questionId, setQuestionId] = useState<string | null>(null)
  const [connectionId, setConnectionId] = useState<string | null>(null)
  const connections = useQuery({
    queryKey: ['tenant', tenantId, 'connections'],
    queryFn: () => api.get<Connection[]>(tenantApi(tenantId, '/connections')),
    enabled: permissions.can('connection:read'),
  })
  const models = (connections.data ?? []).filter((c) => c.connector === 'ai' && c.enabled)
  const chosen = connectionId ?? models[0]?.id ?? null
  const ask = useActionMutation({
    action: (body: Record<string, unknown>) => api.post<Question<T>>(tenantApi(tenantId, `/assistants/${assistant}/questions`), { connectionId: chosen, ...body }),
    invalidate: [],
    onSuccess: (q) => setQuestionId(q.id),
  })
  const question = useQuery({
    queryKey: ['tenant', tenantId, 'assistant-questions', questionId],
    queryFn: () => api.get<Question<T>>(tenantApi(tenantId, `/assistant-questions/${questionId}`)),
    enabled: !!questionId,
    refetchInterval: (q) => (q.state.data && ['DONE', 'FAILED'].includes(q.state.data.status) ? false : 1500),
  })
  const waiting = ask.isPending || (!!questionId && !['DONE', 'FAILED'].includes(question.data?.status ?? ''))
  return { models, chosen, choose: setConnectionId, ask: ask.mutate, waiting, question: question.data ?? null, reset: () => setQuestionId(null) }
}
