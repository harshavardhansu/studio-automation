import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError, apiRequest, errorMessage } from './client'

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
    expect(errorMessage(apiError)).toBe('The request has invalid fields. name: must not be blank (reference e-123)')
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
