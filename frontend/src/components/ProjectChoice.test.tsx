import { MantineProvider } from '@mantine/core'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { useProjectChoice } from './places'
import { ProjectChoice } from './ProjectChoice'

vi.mock('react-oidc-context', () => ({ useAuth: () => ({ user: { access_token: 'token' }, signinRedirect: vi.fn() }) }))
afterEach(cleanup)

type Place = { id: string; name: string; status: string }
const place = (id: string, status = 'ACTIVE'): Place => ({ id, name: `Name of ${id}`, status })

function show(workspaces: Place[], projects: Place[]) {
  vi.stubGlobal('fetch', vi.fn(async (url: string) => new Response(JSON.stringify(url.endsWith('/projects') ? projects : workspaces))))
  function Page() {
    const state = useProjectChoice('t1', (id) => id !== 'forbidden')
    return (
      <>
        <ProjectChoice state={state} />
        <output>{`${state.workspaceId}/${state.projectId}`}</output>
      </>
    )
  }
  render(
    <MantineProvider>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <Page />
      </QueryClientProvider>
    </MantineProvider>,
  )
}
const chosen = () => screen.getByRole('status').textContent

it('chooses what there is only one of', async () => {
  show([place('w1'), place('old', 'ARCHIVED'), place('forbidden')], [place('p1'), place('old', 'ARCHIVED')])
  await waitFor(() => expect(chosen()).toBe('w1/p1'))
  expect(screen.getByRole<HTMLInputElement>('combobox', { name: /^Project/ }).value).toBe('Name of p1')
})

it('leaves the choice where there are several', async () => {
  show([place('w1'), place('w2')], [])
  await waitFor(() => expect(fetch).toHaveBeenCalled())
  expect(chosen()).toBe('null/null')
})

it('says when a workspace has no project', async () => {
  show([place('w1')], [place('old', 'ARCHIVED')])
  expect(await screen.findByText('This workspace has no active project. Create one there first.')).toBeTruthy()
  expect(chosen()).toBe('w1/null')
})
