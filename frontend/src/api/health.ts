export type BackendStatus = 'UP' | 'DOWN' | 'UNREACHABLE'

/**
 * Reads the backend's public liveness probe. Any network failure or non-JSON reply is
 * reported as UNREACHABLE rather than guessed, so the UI never shows a status it did not observe.
 */
export async function fetchBackendStatus(signal?: AbortSignal): Promise<BackendStatus> {
  try {
    const response = await fetch('/actuator/health/liveness', { signal })
    const body: unknown = await response.json()
    const status = (body as { status?: unknown }).status
    return status === 'UP' ? 'UP' : 'DOWN'
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') throw error
    return 'UNREACHABLE'
  }
}
