import { renderHook } from '@testing-library/react'
import { useAuth } from 'react-oidc-context'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { renew } from '../auth/session'
import { ApiError, apiRequest, errorMessage, useApi } from './client'

vi.mock('react-oidc-context', () => ({ useAuth: vi.fn() }))
vi.mock('../auth/session', async (original) => ({ ...(await original<typeof import('../auth/session')>()), renew: vi.fn() }))

afterEach(() => vi.unstubAllGlobals())

function respond(status: number, body: unknown) {
  const fetchMock = vi.fn(async () => ({
    ok: status >= 200 && status < 300,
    status,
    text: async () => (body === undefined ? '' : JSON.stringify(body)),
  }))
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

describe('apiRequest', () => {
  it('sends the bearer token and JSON body to the versioned API', async () => {
    const fetchMock = respond(201, { id: 'a1' })
    await expect(apiRequest('tok', 'POST', '/things', { name: 'x' })).resolves.toEqual({ id: 'a1' })
    expect(fetchMock).toHaveBeenCalledWith('/api/v1/things', {
      method: 'POST',
      headers: { Accept: 'application/json', Authorization: 'Bearer tok', 'Content-Type': 'application/json' },
      body: '{"name":"x"}',
    })
  })

  it('returns undefined for empty successful responses', async () => {
    respond(204, undefined)
    await expect(apiRequest('tok', 'DELETE', '/things/1')).resolves.toBeUndefined()
  })

  it('turns problem details into an ApiError with field errors and reference', async () => {
    respond(400, {
      type: 'urn:studio-automation:problem:validation',
      title: 'Invalid request',
      detail: 'The request has invalid fields.',
      errors: [{ field: 'name', message: 'must not be blank' }],
      errorId: 'e-123',
    })
    const error = await apiRequest('tok', 'POST', '/things', {}).catch((e: unknown) => e)
    expect(error).toBeInstanceOf(ApiError)
    const apiError = error as ApiError
    expect(apiError.status).toBe(400)
    expect(apiError.type).toBe('urn:studio-automation:problem:validation')
    expect(errorMessage(apiError)).toBe('Name: must not be blank. (reference e-123)')
  })

  it('still reports a failure when the error body is not JSON', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => ({ ok: false, status: 502, text: async () => '<html>Bad gateway</html>' })),
    )
    const error = (await apiRequest(undefined, 'GET', '/x').catch((e: unknown) => e)) as ApiError
    expect(error.status).toBe(502)
    expect(error.message).toBe('Request failed with status 502')
  })
})

it.each([
  [{ detail: 'Invalid.', errors: [{ field: 'initialAdminEmail', message: 'must be a well-formed email address' }] }, 'Initial admin email: must be a well-formed email address.'],
  [{ detail: 'Invalid.', errors: [{ field: 'queue.maxAttempts', message: 'must not be null' }, { field: 'name', message: 'must not be null' }] }, 'Queue › max attempts: must not be null. Name: must not be null.'],
  [{ detail: 'The queue is archived.' }, 'The queue is archived.'],
  [{ detail: 'Something went wrong.', errorId: 'abc' }, 'Something went wrong. (reference abc)'],
])('says what is wrong in words', (problem, message) => {
  expect(errorMessage(new ApiError(400, problem))).toBe(message)
})

describe('useApi', () => {
  const signinRedirect = vi.fn()
  function setup(renewed: () => Promise<string | null>, accepted: string) {
    vi.mocked(useAuth).mockReturnValue({ user: { access_token: 'old' }, signinRedirect } as never)
    vi.mocked(renew).mockReset().mockImplementation(renewed)
    signinRedirect.mockReset()
    const used: string[] = []
    vi.stubGlobal('fetch', vi.fn(async (_: string, options: RequestInit) => {
      const token = (options.headers as Record<string, string>).Authorization.replace('Bearer ', '')
      used.push(token)
      return token === accepted ? new Response('{"done":true}') : new Response('{"detail":"Authentication is required."}', { status: 401 })
    }))
    return { api: renderHook(() => useApi()).result.current, used }
  }

  it('repeats a request with a new token when the old one is no longer accepted', async () => {
    const { api, used } = setup(async () => 'fresh', 'fresh')
    await expect(api.post('/things', { name: 'x' })).resolves.toEqual({ done: true })
    await expect(api.upload('/files', new Blob(['x']))).resolves.toEqual({ done: true })
    await expect(api.blob('/pictures/1')).resolves.toBeTruthy()
    expect(used).toEqual(['old', 'fresh', 'old', 'fresh', 'old', 'fresh'])
    expect(signinRedirect).not.toHaveBeenCalled()
  })

  it('leads to the sign-in only when the session has ended', async () => {
    const ended = setup(async () => null, 'none')
    await expect(ended.api.get('/things')).rejects.toThrow('Authentication is required.')
    expect(signinRedirect).toHaveBeenCalledTimes(1)
    // Without a connection, people keep their page.
    const away = setup(() => Promise.reject(new TypeError('Failed to fetch')), 'none')
    await expect(away.api.get('/things')).rejects.toThrow('Failed to fetch')
    // Nor may a server that refuses every token send them round in circles.
    const strange = setup(async () => 'fresh', 'none')
    await expect(strange.api.get('/things')).rejects.toThrow('Authentication is required.')
    expect(signinRedirect).not.toHaveBeenCalled()
  })
})
