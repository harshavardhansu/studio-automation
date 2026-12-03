import { useCallback, useMemo } from 'react'
import { useAuth } from 'react-oidc-context'

export type FieldError = { field: string; message: string }

/** An error response from the platform API (RFC 9457 Problem Details). */
export class ApiError extends Error {
  readonly status: number
  readonly type: string
  readonly title: string
  readonly errors: FieldError[]
  readonly errorId?: string

  constructor(status: number, problem: Record<string, unknown> | undefined) {
    const detail = typeof problem?.detail === 'string' ? problem.detail : `Request failed with status ${status}`
    super(detail)
    this.status = status
    this.type = typeof problem?.type === 'string' ? problem.type : 'about:blank'
    this.title = typeof problem?.title === 'string' ? problem.title : 'Request failed'
    this.errors = Array.isArray(problem?.errors) ? (problem.errors as FieldError[]) : []
    this.errorId = typeof problem?.errorId === 'string' ? problem.errorId : undefined
  }

  /** A single human-readable message including field errors and the support reference. */
  describe(): string {
    const fields = this.errors.map((e) => `${e.field}: ${e.message}`).join('; ')
    const reference = this.errorId ? ` (reference ${this.errorId})` : ''
    return `${this.message}${fields ? ` ${fields}` : ''}${reference}`
  }
}

type Method = 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE'

export async function apiRequest<T>(token: string | undefined, method: Method, path: string, body?: unknown): Promise<T> {
  const headers: Record<string, string> = { Accept: 'application/json' }
  if (token) headers.Authorization = `Bearer ${token}`
  if (body !== undefined) headers['Content-Type'] = 'application/json'
  const response = await fetch(`/api/v1${path}`, {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  const text = await response.text()
  let data: unknown = undefined
  if (text) {
    try {
      data = JSON.parse(text)
    } catch {
      data = undefined
    }
  }
  if (!response.ok) {
    throw new ApiError(response.status, data as Record<string, unknown> | undefined)
  }
  return data as T
}

/** API functions bound to the signed-in user's access token. */
export function useApi() {
  const auth = useAuth()
  const token = auth.user?.access_token
  const request = useCallback(
    async <T,>(method: Method, path: string, body?: unknown): Promise<T> => {
      try {
        return await apiRequest<T>(token, method, path, body)
      } catch (error) {
        if (error instanceof ApiError && error.status === 401) {
          // The session ended (expired or revoked): sign in again and come back here.
          void auth.signinRedirect({ state: { returnTo: window.location.pathname + window.location.search } })
        }
        throw error
      }
    },
    [token, auth],
  )
  return useMemo(
    () => ({
      get: <T,>(path: string) => request<T>('GET', path),
      post: <T,>(path: string, body?: unknown) => request<T>('POST', path, body ?? {}),
      put: <T,>(path: string, body?: unknown) => request<T>('PUT', path, body),
      patch: <T,>(path: string, body: unknown) => request<T>('PATCH', path, body),
      del: (path: string) => request<void>('DELETE', path),
    }),
    [request],
  )
}

export function errorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.describe()
  if (error instanceof Error) return error.message
  return 'Unexpected error'
}
