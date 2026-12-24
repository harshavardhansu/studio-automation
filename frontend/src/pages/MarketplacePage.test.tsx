import { MantineProvider } from '@mantine/core'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { chosenNames, type Installation, type PackageDetail, type PackageSummary } from '../api/packages'
import { SimpleText } from '../components/SimpleText'
import { MarketplacePage } from './MarketplacePage'

vi.mock('react-oidc-context', () => ({ useAuth: () => ({ user: { access_token: 'token' }, signinRedirect: vi.fn() }) }))

const MARK = '0123-4567-89ab-cdef-0123-4567-89ab-cdef'
const summary: PackageSummary = {
  packageId: 'acme/report', version: '1.1.0', versions: ['1.1.0', '1.0.0'], name: 'Report', summary: 'Mails a report', publisher: 'Acme', license: 'MIT', fingerprint: MARK, workflows: 1, installations: 1,
}
const detail: PackageDetail = {
  package: summary, readme: '# Report\n\n1. Do **this**\n2. Then `that`', workflows: [{ key: 'report', name: 'Report', description: '', calls: [] }],
  needs: [{ kind: 'CONNECTION', name: 'mail', detail: 'email' }, { kind: 'SETTING', name: 'report.to', detail: 'STRING' }, { kind: 'ROLE', name: 'Ask', detail: '' }],
  effects: ['Changes something with Email: Send mail'], problems: [],
}
const installation: Installation = {
  id: 'i1', packageId: 'acme/report', version: '1.0.0', newest: '1.1.0', name: 'Report', prefix: '', projectId: 'p', workspaceId: 'w', installedBy: 'admin@test', installedAt: '2026-12-24T08:00:00Z', updatedAt: '2026-12-24T08:00:00Z',
  items: [{ key: 'report', automationId: 'a', automationName: 'Report', publishedVersion: null, changed: true, errors: ['Approver role is required.'] }],
}
let permissions: string[] = []
let trusted = false
const sent: { method: string; path: string; body: unknown }[] = []

beforeEach(() => {
  permissions = ['package:read', 'package:manage', 'package:publish']
  trusted = false
  sent.length = 0
  vi.stubGlobal('fetch', vi.fn(async (url: string, options?: RequestInit) => {
    const path = url.replace('/api/v1/tenants/t1', '')
    const method = options?.method ?? 'GET'
    const body = typeof options?.body === 'string' ? (JSON.parse(options.body) as Record<string, unknown>) : options?.body
    if (method !== 'GET') sent.push({ method, path, body })
    const reply = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status })
    if (path === '/me/access') return reply({ tenantId: 't1', tenantWide: permissions, workspaces: {} })
    if (path === '/packages' && method === 'POST')
      return trusted ? reply(detail) : reply({ type: 'urn:studio-automation:problem:publisher-not-trusted', detail: 'x', publisher: 'Acme', fingerprint: MARK }, 409)
    if (path === '/packages') return reply([summary, { ...summary, packageId: 'studio/x', name: 'Built in', fingerprint: null, installations: 0 }])
    if (path === '/packages/acme/report/1.1.0') return reply(detail)
    if (path === '/package-installations') return reply([installation])
    if (path === '/package-installations/i1/update' && (body as { changed: string }).changed === 'refuse')
      return reply({ type: 'urn:studio-automation:problem:workflows-changed', detail: 'x', changed: ['Report'] }, 409)
    if (path === '/trusted-publishers') {
      if (method === 'POST') trusted = true
      return reply([])
    }
    if (path === '/packages/own-key') return reply({ fingerprint: null })
    if (path === '/workspaces') return reply([{ id: 'w', name: 'Finance', status: 'ACTIVE' }])
    if (path === '/workspaces/w/projects') return reply([{ id: 'p', name: 'AP', status: 'ACTIVE' }])
    if (path.endsWith('/installations')) return reply(installation)
    return reply([])
  }))
})
afterEach(cleanup)

function show(tab = 'packages') {
  render(
    <MantineProvider>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter initialEntries={[`/t/t1/marketplace?tab=${tab}`]}>
          <Routes>
            <Route path="/t/:tenantId/marketplace" element={<MarketplacePage />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>
    </MantineProvider>,
  )
}

it('asks before it trusts the key of an unknown publisher', async () => {
  show()
  await screen.findByRole('article', { name: 'Report' })
  const file = new File(['zip'], 'report.studiopkg')
  fireEvent.change(await screen.findByLabelText('Package file'), { target: { files: [file] } })
  expect(await screen.findByText(MARK)).toBeTruthy()
  expect(sent.map((s) => s.path)).toEqual(['/packages'])
  fireEvent.click(screen.getByRole('button', { name: 'Trust this key and upload' }))
  // The details of the new package open: what it can do and what it needs.
  expect(await screen.findByText('Changes something with Email: Send mail')).toBeTruthy()
  expect(sent[1]).toEqual({ method: 'POST', path: '/trusted-publishers', body: { name: 'Acme', fingerprint: MARK } })
})

it('installs with the names of this tenant', async () => {
  show()
  fireEvent.click(within(await screen.findByRole('article', { name: 'Report' })).getByRole('button', { name: 'Details' }))
  fireEvent.click(await screen.findByRole('button', { name: 'Install' }))
  fireEvent.change(await screen.findByRole('combobox', { name: "Connection 'mail' (email)" }), { target: { value: 'office_mail' } })
  for (const [label, option] of [['Workspace', 'Finance'], ['Project', 'AP']]) {
    const input = screen.getByRole('combobox', { name: label })
    await waitFor(() => expect(input.hasAttribute('disabled')).toBe(false))
    fireEvent.click(input)
    fireEvent.click(await screen.findByRole('option', { name: option, hidden: true }))
  }
  fireEvent.click(screen.getByRole('button', { name: 'Install' }))
  expect(await screen.findByText('Approver role is required.')).toBeTruthy()
  expect(sent).toEqual([{ method: 'POST', path: '/packages/acme/report/1.1.0/installations', body: { projectId: 'p', prefix: '', names: { connections: { mail: 'office_mail' } }, publish: false } }])
})

it('does not overwrite changes without a decision', async () => {
  show('installed')
  expect(await screen.findByText('1.1.0 is available')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Update' }))
  const dialog = await screen.findByRole('dialog')
  fireEvent.click(within(dialog).getByRole('button', { name: 'Update' }))
  expect(await screen.findByText('Somebody changed Report')).toBeTruthy()
  fireEvent.click(within(dialog).getByRole('button', { name: 'Update' }))
  await waitFor(() => expect(sent.map((s) => (s.body as { changed: string }).changed)).toEqual(['refuse', 'keep']))
})

it('offers nothing to members who may only look', async () => {
  permissions = ['package:read']
  show()
  fireEvent.click(within(await screen.findByRole('article', { name: 'Built in' })).getByRole('button', { name: 'Details' }))
  expect(screen.queryByRole('button', { name: 'Upload a package' })).toBeNull()
  expect(screen.queryByRole('button', { name: 'Install' })).toBeNull()
})

it('sends only names that differ', () => {
  expect(chosenNames(detail.needs, { 'CONNECTION:mail': 'mail', 'SETTING:report.to': ' alerts.to ', 'ROLE:Ask': 'x' })).toEqual({ settings: { 'report.to': 'alerts.to' } })
})

it('shows guides of strangers as text, never as links or HTML', () => {
  const { container } = render(
    <MantineProvider>
      <SimpleText text={'# Hi\n\n<img src=x onerror=alert(1)> [click](https://evil.example)\n\n- one\n  more\n- two\n\n    code'} />
    </MantineProvider>,
  )
  expect(container.querySelectorAll('img, a, script')).toHaveLength(0)
  expect(screen.getByText(/<img src=x onerror=alert\(1\)>/)).toBeTruthy()
  expect(screen.getAllByRole('listitem').map((i) => i.textContent)).toEqual(['one more', 'two'])
})
