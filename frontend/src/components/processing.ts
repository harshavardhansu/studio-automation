import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { useApi } from '../api/client'
import type { ExecutionPolicy } from '../api/governance'
import { tenantApi } from '../api/hooks'
import type { Automation, AutomationVersion, Environment, Execution, Page } from '../api/types'
import type { VersionDetail } from '../studio/types'
import { needed } from './inputs'

/** The choice of an automation for a document. The automation gets the document's id in its input "document". */
export function useProcessing(tenantId: string, workspaceId: string | null) {
  const api = useApi()
  const [automationId, setAutomationId] = useState<string | null>(null)
  const [environmentId, setEnvironmentId] = useState<string | null>(null)
  const automations = useQuery({
    queryKey: ['tenant', tenantId, 'automations', 'picker'],
    queryFn: () => api.get<Page<Automation>>(tenantApi(tenantId, '/automations?size=200')),
    enabled: !!workspaceId,
  })
  const environments = useQuery({
    queryKey: ['tenant', tenantId, 'environments'],
    queryFn: () => api.get<Environment[]>(tenantApi(tenantId, '/environments')),
    enabled: !!automationId,
  })
  const policy = useQuery({
    queryKey: ['tenant', tenantId, 'execution-policy'],
    queryFn: () => api.get<ExecutionPolicy>(tenantApi(tenantId, '/execution-policy')),
    enabled: !!automationId,
    retry: false,
  })
  /** Why the newest version cannot work on a document; null when it can. */
  const problem = useQuery({
    queryKey: ['tenant', tenantId, 'automations', automationId, 'takes-document'],
    queryFn: async () => {
      const versions = await api.get<AutomationVersion[]>(tenantApi(tenantId, `/automations/${automationId}/versions`))
      const latest = versions.filter((v) => v.status === 'PUBLISHED').sort((a, b) => b.versionNumber - a.versionNumber)[0]
      if (!latest) return 'It has no published version.'
      const detail = await api.get<VersionDetail>(tenantApi(tenantId, `/automations/${automationId}/versions/${latest.id}`))
      const inputs = (detail.definition?.arguments ?? []).filter((a) => a.direction === 'IN')
      if (!inputs.some((a) => a.name === 'document')) return 'Its newest version has no input named document.'
      const others = inputs.filter((a) => a.name !== 'document' && needed(a)).map((a) => a.name)
      return others.length === 0 ? null : `It also needs ${others.join(', ')}. Start it on its own page.`
    },
    enabled: !!automationId,
  })
  const environmentRequired = policy.data?.environmentRequired ?? false
  return {
    workspaceId,
    automationId,
    setAutomationId,
    environmentId,
    setEnvironmentId,
    environmentRequired,
    problem: problem.data ?? null,
    choices: (automations.data?.items ?? [])
      .filter((a) => a.workspaceId === workspaceId && a.status === 'ACTIVE' && a.latestVersion !== null)
      .map((a) => ({ value: a.id, label: a.name })),
    places: (environments.data ?? []).filter((e) => e.status === 'ACTIVE').map((e) => ({ value: e.id, label: e.stopped ? `${e.name} (stopped)` : e.name, disabled: e.stopped })),
    ready: automationId !== null && problem.data === null && (!environmentRequired || environmentId !== null),
    start: (documentId: string) => api.post<Execution>(tenantApi(tenantId, '/executions'), { automationId, environmentId, inputs: { document: documentId } }),
  }
}
