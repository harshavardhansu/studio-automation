import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { useApi } from '../api/client'
import { tenantApi } from '../api/hooks'
import type { Project, Workspace } from '../api/types'

/** The choice of a workspace and of a project in it. Where there is only one, it is chosen already. */
export function useProjectChoice(tenantId: string, allowed: (workspaceId: string) => boolean, enabled = true) {
  const api = useApi()
  const [chosenWorkspace, setWorkspace] = useState<string | null>(null)
  const [chosenProject, setProject] = useState<string | null>(null)
  const workspaces = useQuery({
    queryKey: ['tenant', tenantId, 'workspaces'],
    queryFn: () => api.get<Workspace[]>(tenantApi(tenantId, '/workspaces')),
    enabled,
  })
  const usable = (workspaces.data ?? []).filter((w) => w.status === 'ACTIVE' && allowed(w.id))
  const workspaceId = chosenWorkspace ?? (usable.length === 1 ? usable[0].id : null)
  const projects = useQuery({
    queryKey: ['tenant', tenantId, 'workspaces', workspaceId, 'projects'],
    queryFn: () => api.get<Project[]>(tenantApi(tenantId, `/workspaces/${workspaceId}/projects`)),
    enabled: enabled && !!workspaceId,
  })
  const active = (projects.data ?? []).filter((p) => p.status === 'ACTIVE')
  return {
    workspaces: usable.map((w) => ({ value: w.id, label: w.name })),
    projects: active.map((p) => ({ value: p.id, label: p.name })),
    workspaceId,
    projectId: chosenProject ?? (active.length === 1 ? active[0].id : null),
    /** The workspace has no project that could be chosen. */
    empty: projects.data !== undefined && active.length === 0,
    setWorkspace: (id: string | null) => {
      setWorkspace(id)
      setProject(null)
    },
    setProject,
  }
}
