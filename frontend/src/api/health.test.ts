import { afterEach, describe, expect, it, vi } from 'vitest'
import { fetchBackendStatus } from './health'

afterEach(() => vi.unstubAllGlobals())

function stubFetch(impl: () => Promise<unknown>) {
  vi.stubGlobal('fetch', vi.fn(impl))
}

describe('fetchBackendStatus', () => {
  it('reports UP only when the backend says UP', async () => {
    stubFetch(async () => ({ json: async () => ({ status: 'UP' }) }))
    await expect(fetchBackendStatus()).resolves.toBe('UP')
  })

  it('reports DOWN for any other backend status', async () => {
    stubFetch(async () => ({ json: async () => ({ status: 'OUT_OF_SERVICE' }) }))
    await expect(fetchBackendStatus()).resolves.toBe('DOWN')
  })

  it('reports UNREACHABLE when the request fails', async () => {
    stubFetch(async () => {
      throw new TypeError('network error')
    })
    await expect(fetchBackendStatus()).resolves.toBe('UNREACHABLE')
  })

  it('reports UNREACHABLE when the reply is not JSON', async () => {
    stubFetch(async () => ({
      json: async () => {
        throw new SyntaxError('Unexpected token <')
      },
    }))
    await expect(fetchBackendStatus()).resolves.toBe('UNREACHABLE')
  })
})
