import { useCallback, useMemo } from 'react'
import { useAuth } from 'react-oidc-context'
import { renew, signInAgain } from '../auth/session'

export type FieldError = { field: string; message: string }

/** "queue.maxAttempts" becomes "Queue › max attempts". */
const readable = (field: string) =>
  (field.charAt(0).toUpperCase() + field.slice(1)).replace(/([a-z0-9])([A-Z])/g, (_, a: string, b: string) => `${a} ${b.toLowerCase()}`).replaceAll('.', ' › ')

/** An error response from the platform API (RFC 9457 Problem Details). */
export class ApiError extends Error {
  readonly status: number
  readonly type: string
  readonly title: string
  readonly errors: FieldError[]
  readonly errorId?: string
  /** The full problem body, for extension members such as workflow validation issues. */
  readonly problem: Record<string, unknown>

  constructor(status: number, problem: Record<string, unknown> | undefined) {
    const detail = typeof problem?.detail === 'string' ? problem.detail : `Request failed with status ${status}`
    super(detail)
    this.status = status
    this.type = typeof problem?.type === 'string' ? problem.type : 'about:blank'
    this.title = typeof problem?.title === 'string' ? problem.title : 'Request failed'
    this.errors = Array.isArray(problem?.errors) ? (problem.errors as FieldError[]) : []
    this.errorId = typeof problem?.errorId === 'string' ? problem.errorId : undefined
    this.problem = problem ?? {}
  }

  /** A single human-readable message including field errors and the support reference. */
  describe(): string {
    const fields = this.errors.map((e) => `${readable(e.field)}: ${e.message}.`).join(' ')
    const reference = this.errorId ? ` (reference ${this.errorId})` : ''
    return `${fields || this.message}${reference}`
  }
}

type Method = 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE'

export async function apiRequest<T>(
  token: string | undefined,
  method: Method,
  path: string,
  body?: unknown,
  extraHeaders?: Record<string, string>,
): Promise<T> {
  const headers: Record<string, string> = { Accept: 'application/json', ...extraHeaders }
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
  const signedIn = useCallback(
    async <T,>(ask: (token: string | undefined) => Promise<T>): Promise<T> => {
      try {
        return await ask(token)
      } catch (error) {
        if (!(error instanceof ApiError) || error.status !== 401) throw error
        // The token is too old, for example after the computer slept. The server has done nothing with the request yet.
        const fresh = await renew()
        if (fresh) return ask(fresh)
        // The session ended (expired or revoked): sign in again and come back here.
        void signInAgain(auth)
        throw error
      }
    },
    [token, auth],
  )
  const request = useCallback(
    <T,>(method: Method, path: string, body?: unknown, headers?: Record<string, string>) =>
      signedIn((current) => apiRequest<T>(current, method, path, body, headers)),
    [signedIn],
  )
  return useMemo(
    () => ({
      get: <T,>(path: string) => request<T>('GET', path),
      post: <T,>(path: string, body?: unknown) => request<T>('POST', path, body ?? {}),
      postWithHeaders: <T,>(path: string, body: unknown, headers: Record<string, string>) =>
        request<T>('POST', path, body, headers),
      put: <T,>(path: string, body?: unknown) => request<T>('PUT', path, body),
      patch: <T,>(path: string, body: unknown) => request<T>('PATCH', path, body),
      del: (path: string) => request<void>('DELETE', path),
      /** Sends a file as it is. The server decides by its content what kind of file it is. */
      upload: <T,>(path: string, file: Blob) =>
        signedIn(async (current): Promise<T> => {
          const response = await fetch(`/api/v1${path}`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/octet-stream', ...(current ? { Authorization: `Bearer ${current}` } : {}) },
            body: file,
          })
          const answer = (await response.json().catch(() => undefined)) as Record<string, unknown> | undefined
          if (!response.ok) throw new ApiError(response.status, answer)
          return answer as T
        }),
      /** Fetches a binary response (for example an evidence screenshot) as a blob. */
      blob: (path: string) =>
        signedIn(async (current) => {
          const response = await fetch(`/api/v1${path}`, { headers: current ? { Authorization: `Bearer ${current}` } : {} })
          if (!response.ok) throw new ApiError(response.status, undefined)
          return response.blob()
        }),
      /** Downloads a file response and saves it under the server-provided file name. With a body: as a POST request. */
      download: (path: string, fallbackName: string, body?: unknown) =>
        signedIn(async (current) => {
          const response = await fetch(`/api/v1${path}`, {
            headers: { ...(current ? { Authorization: `Bearer ${current}` } : {}), ...(body === undefined ? {} : { 'Content-Type': 'application/json' }) },
            ...(body === undefined ? {} : { method: 'POST', body: JSON.stringify(body) }),
          })
          if (!response.ok) {
            const text = await response.text()
            let problem: Record<string, unknown> | undefined
            try {
              problem = text ? (JSON.parse(text) as Record<string, unknown>) : undefined
            } catch {
              problem = undefined
            }
            throw new ApiError(response.status, problem)
          }
          const disposition = response.headers.get('Content-Disposition') ?? ''
          const encoded = /filename\*=UTF-8''([^;]+)/.exec(disposition)?.[1]
          const name = encoded ? decodeURIComponent(encoded) : (/filename="?([^";]+)"?/.exec(disposition)?.[1] ?? fallbackName)
          saveFile(await response.blob(), name)
        }),
    }),
    [request, signedIn],
  )
}

/** Offers a blob to the user as a file download. */
export function saveFile(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = name
  document.body.appendChild(link)
  link.click()
  link.remove()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

export function errorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.describe()
  if (error instanceof Error) return error.message
  return 'Unexpected error'
}
