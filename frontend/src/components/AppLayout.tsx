import {
  ActionIcon,
  Alert,
  AppShell,
  Badge,
  Burger,
  Group,
  Indicator,
  Menu,
  NavLink,
  Select,
  Stack,
  Text,
  Tooltip,
} from '@mantine/core'
import { useDisclosure } from '@mantine/hooks'
import {
  IconAdjustments,
  IconChecklist,
  IconPlayerPlay,
  IconPlugConnected,
  IconStack2,
  IconTransfer,
  IconDeviceDesktop,
  IconBell,
  IconBellRinging,
  IconBuildingSkyscraper,
  IconChartBar,
  IconFileText,
  IconFolders,
  IconGauge,
  IconHistory,
  IconKey,
  IconLogout,
  IconPackages,
  IconRobot,
  IconRocket,
  IconServer2,
  IconShieldCheck,
  IconSparkles,
  IconUsers,
} from '@tabler/icons-react'
import { useQuery } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { useAuth } from 'react-oidc-context'
import { NavLink as RouterNavLink, Outlet, useLocation, useNavigate, useParams } from 'react-router'
import { ApiError, errorMessage, useApi } from '../api/client'
import { fetchBackendStatus } from '../api/health'
import { useAccess, useMe } from '../api/hooks'
import type { AlertSummary } from '../api/operations'
import { forgetAll } from '../studio/unsaved'
import { Loading, PageHeader } from './common'

type NavItem = { label: string; to: string; icon: ReactNode; visible: boolean; badge?: number }

export function AppLayout() {
  const [opened, { toggle, close }] = useDisclosure()
  const auth = useAuth()
  const me = useMe()
  const { tenantId } = useParams()
  const navigate = useNavigate()
  const location = useLocation()
  const api = useApi()
  const access = useAccess(tenantId)
  // Without these two, no page can be shown. A page that asked for them again would only be refused again, for ever.
  const refused = me.data ? (access.data ? null : access.error) : me.error
  const unread = useQuery({
    queryKey: ['tenant', tenantId, 'notifications', 'unread'],
    queryFn: () => api.get<{ unread: number }>(`/tenants/${tenantId}/notifications/unread-count`),
    enabled: !!tenantId,
    refetchInterval: 30_000,
  })
  const approvals = useQuery({
    queryKey: ['tenant', tenantId, 'approvals'],
    queryFn: () => api.get<unknown[]>(`/tenants/${tenantId}/approvals`),
    enabled: !!tenantId,
    refetchInterval: 30_000,
  })
  const p = access.permissions
  const watches = p.canAnywhere('monitor:read')
  const alerts = useQuery({
    queryKey: ['tenant', tenantId, 'alerts', 'summary'],
    queryFn: () => api.get<AlertSummary>(`/tenants/${tenantId}/alerts/summary`),
    enabled: !!tenantId && watches,
    refetchInterval: 30_000,
  })
  const backend = useQuery({ queryKey: ['backend-status'], queryFn: ({ signal }) => fetchBackendStatus(signal), refetchInterval: 30_000 })

  const base = tenantId ? `/t/${tenantId}` : ''
  const sections: [string, NavItem[]][] = tenantId
    ? [
        ['', [{ label: 'Dashboard', to: base, icon: <IconGauge size={18} />, visible: true }]],
        [
          'Build',
          [
            { label: 'Workspaces', to: `${base}/workspaces`, icon: <IconFolders size={18} />, visible: p.canAnywhere('workspace:read') },
            { label: 'Automations', to: `${base}/automations`, icon: <IconRobot size={18} />, visible: p.canAnywhere('automation:read') },
            { label: 'Marketplace', to: `${base}/marketplace`, icon: <IconPackages size={18} />, visible: p.can('package:read') },
            { label: 'Migration', to: `${base}/migration`, icon: <IconTransfer size={18} />, visible: p.canAnywhere('migration:read') },
          ],
        ],
        [
          'Run',
          [
            { label: 'Executions', to: `${base}/executions`, icon: <IconPlayerPlay size={18} />, visible: p.canAnywhere('execution:read') },
            { label: 'Approvals', to: `${base}/approvals`, icon: <IconChecklist size={18} />, visible: true, badge: approvals.data?.length },
            { label: 'Documents', to: `${base}/documents`, icon: <IconFileText size={18} />, visible: p.canAnywhere('document:read') || p.can('document:design') },
            { label: 'Work queues', to: `${base}/queues`, icon: <IconStack2 size={18} />, visible: p.canAnywhere('queue:read') },
            { label: 'Workers', to: `${base}/workers`, icon: <IconDeviceDesktop size={18} />, visible: p.can('worker:read') },
          ],
        ],
        [
          'Watch',
          [
            { label: 'Monitoring', to: `${base}/monitoring`, icon: <IconBellRinging size={18} />, visible: watches, badge: alerts.data?.open },
            { label: 'Insights', to: `${base}/insights`, icon: <IconChartBar size={18} />, visible: p.canAnywhere('insight:read') },
          ],
        ],
        [
          'Connect',
          [
            { label: 'Connections', to: `${base}/connections`, icon: <IconPlugConnected size={18} />, visible: p.can('connection:read') },
            { label: 'Credentials', to: `${base}/credentials`, icon: <IconKey size={18} />, visible: p.can('credential:read') },
            { label: 'AI', to: `${base}/ai`, icon: <IconSparkles size={18} />, visible: p.canAnywhere('assistant:use') || p.can('connection:read') },
          ],
        ],
        [
          'Govern',
          [
            { label: 'Environments', to: `${base}/environments`, icon: <IconServer2 size={18} />, visible: p.can('environment:read') },
            { label: 'Releases', to: `${base}/releases`, icon: <IconRocket size={18} />, visible: p.canAnywhere('automation:read') },
            { label: 'Users & access', to: `${base}/access`, icon: <IconUsers size={18} />, visible: p.can('user:read') || p.can('role:read') },
            { label: 'Governance', to: `${base}/governance`, icon: <IconShieldCheck size={18} />, visible: p.can('governance:read') },
            { label: 'Audit history', to: `${base}/audit`, icon: <IconHistory size={18} />, visible: p.can('audit:read') },
            { label: 'Configuration', to: `${base}/configuration`, icon: <IconAdjustments size={18} />, visible: p.can('config:read') },
          ],
        ],
        ['', [{ label: 'Notifications', to: `${base}/notifications`, icon: <IconBell size={18} />, visible: true, badge: unread.data?.unread }]],
      ]
    : []

  const signOut = () => {
    forgetAll()
    void auth.signoutRedirect()
  }
  const tenants = me.data?.tenants ?? []
  const currentTenant = tenants.find((t) => t.id === tenantId)

  return (
    <AppShell header={{ height: 56 }} navbar={{ width: 250, breakpoint: 'sm', collapsed: { mobile: !opened } }} padding="lg">
      <AppShell.Header>
        <Group h="100%" px="md" justify="space-between" wrap="nowrap">
          <Group gap="sm" wrap="nowrap">
            <Burger opened={opened} onClick={toggle} hiddenFrom="sm" size="sm" aria-label="Toggle navigation" />
            <Text fz="h4" fw={700} style={{ whiteSpace: 'nowrap' }}>
              STUDIO AUTOMATION
            </Text>
            {backend.data && backend.data !== 'UP' && (
              <Badge color="red" variant="light">
                Backend {backend.data}
              </Badge>
            )}
          </Group>
          <Group gap="xs" wrap="nowrap">
            {tenantId && (
              <Tooltip label="Notifications">
                <Indicator disabled={!unread.data?.unread} label={unread.data?.unread} size={16}>
                  <ActionIcon variant="subtle" aria-label="Notifications" onClick={() => navigate(`${base}/notifications`)}>
                    <IconBell size={20} />
                  </ActionIcon>
                </Indicator>
              </Tooltip>
            )}
            <Menu position="bottom-end">
              <Menu.Target>
                <ActionIcon variant="light" radius="xl" size="lg" aria-label="Account">
                  {(me.data?.displayName ?? '?').slice(0, 1).toUpperCase()}
                </ActionIcon>
              </Menu.Target>
              <Menu.Dropdown>
                <Menu.Label>
                  <Text size="sm" fw={500}>
                    {me.data?.displayName}
                  </Text>
                  <Text size="xs" c="dimmed">
                    {me.data?.email}
                  </Text>
                </Menu.Label>
                <Menu.Divider />
                <Menu.Item leftSection={<IconLogout size={16} />} onClick={signOut}>
                  Sign out
                </Menu.Item>
              </Menu.Dropdown>
            </Menu>
          </Group>
        </Group>
      </AppShell.Header>

      <AppShell.Navbar p="sm" style={{ overflowY: 'auto' }}>
        <Stack gap="sm">
          {tenants.length > 0 && (
            <Select
              label="Tenant"
              data={tenants.map((t) => ({ value: t.id, label: `${t.name} (${t.organizationName})${t.status === 'ACTIVE' ? '' : ', suspended'}` }))}
              value={tenantId ?? null}
              onChange={(value) => {
                if (value) {
                  navigate(`/t/${value}`)
                  close()
                }
              }}
              allowDeselect={false}
              comboboxProps={{ withinPortal: true }}
            />
          )}
          {sections
            .map(([name, items]) => [name, items.filter((item) => item.visible)] as const)
            .filter(([, items]) => items.length > 0)
            .map(([name, items]) => (
              <Stack key={name || items[0].label} gap={0}>
                {name && (
                  <Text size="xs" c="dimmed" fw={600} px="xs" mb={2}>
                    {name}
                  </Text>
                )}
                {items.map((item) => (
                  <NavLink
                    key={item.to}
                    component={RouterNavLink}
                    to={item.to}
                    end={item.to === base}
                    label={item.label}
                    leftSection={item.icon}
                    rightSection={item.badge ? <Badge size="xs" circle>{item.badge}</Badge> : undefined}
                    onClick={close}
                    py={6}
                  />
                ))}
              </Stack>
            ))}
          {me.data?.platformAdmin && (
            <NavLink
              component={RouterNavLink}
              to="/platform"
              label="Platform administration"
              leftSection={<IconBuildingSkyscraper size={18} />}
              onClick={close}
            />
          )}
        </Stack>
      </AppShell.Navbar>

      <AppShell.Main>
        {tenantId && me.data && !currentTenant && !location.pathname.startsWith('/platform') ? (
          <>
            <PageHeader title="Tenant not available" />
            <Alert color="orange">You are not a member of this tenant, or your access was removed.</Alert>
          </>
        ) : refused ? (
          <>
            <PageHeader title={refused instanceof ApiError && refused.status === 403 ? 'No access' : 'Could not load data'} />
            <Alert color="red">{errorMessage(refused)}</Alert>
          </>
        ) : me.isPending || (tenantId && access.isPending) ? (
          <Loading />
        ) : (
          <Outlet />
        )}
      </AppShell.Main>
    </AppShell>
  )
}
