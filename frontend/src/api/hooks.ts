import { useQuery } from '@tanstack/react-query'
import { useParams } from 'react-router'
import { Permissions } from './access'
import { useApi } from './client'
import type { Access, Me } from './types'

export function useMe() {
  const api = useApi()
  return useQuery({ queryKey: ['me'], queryFn: () => api.get<Me>('/me') })
}

/** The tenant in the current URL (/t/:tenantId/...). */
export function useTenantId(): string {
  const { tenantId } = useParams()
  if (!tenantId) throw new Error('useTenantId used outside a tenant route')
  return tenantId
}

export function useAccess(tenantId: string | undefined) {
  const api = useApi()
  const query = useQuery({
    queryKey: ['tenant', tenantId, 'access'],
    queryFn: () => api.get<Access>(`/tenants/${tenantId}/me/access`),
    enabled: !!tenantId,
  })
  return { ...query, permissions: new Permissions(query.data) }
}

/** Path helper for tenant-scoped API resources. */
export function tenantApi(tenantId: string, path: string): string {
  return `/tenants/${tenantId}${path}`
}
