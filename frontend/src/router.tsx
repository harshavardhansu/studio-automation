import { createBrowserRouter } from 'react-router'
import { RequireAuth } from './auth/RequireAuth'
import { AppLayout } from './components/AppLayout'
import { Loading } from './components/common'
import { RouteError } from './components/RouteError'
import { AccessPage } from './pages/AccessPage'
import { AiPage } from './pages/AiPage'
import { ApprovalsPage } from './pages/ApprovalsPage'
import { ExecutionDetailPage } from './pages/ExecutionDetailPage'
import { ExecutionsPage } from './pages/ExecutionsPage'
import { QueueDetailPage } from './pages/QueueDetailPage'
import { WorkerDetailPage } from './pages/WorkerDetailPage'
import { WorkersPage } from './pages/WorkersPage'
import { QueuesPage } from './pages/QueuesPage'
import { AuditPage } from './pages/AuditPage'
import { AutomationDetailPage } from './pages/AutomationDetailPage'
import { AutomationsPage } from './pages/AutomationsPage'
import { ConfigurationPage } from './pages/ConfigurationPage'
import { ConnectionsPage } from './pages/ConnectionsPage'
import { CredentialsPage } from './pages/CredentialsPage'
import { DashboardPage } from './pages/DashboardPage'
import { DocumentPage } from './pages/DocumentPage'
import { DocumentsPage } from './pages/DocumentsPage'
import { EnvironmentsPage } from './pages/EnvironmentsPage'
import { GovernancePage } from './pages/GovernancePage'
import { HomePage } from './pages/HomePage'
import { InsightsPage } from './pages/InsightsPage'
import { MarketplacePage } from './pages/MarketplacePage'
import { MigrationBotPage } from './pages/MigrationBotPage'
import { MigrationPage } from './pages/MigrationPage'
import { MigrationProjectPage } from './pages/MigrationProjectPage'
import { MonitoringPage } from './pages/MonitoringPage'
import { NotificationsPage } from './pages/NotificationsPage'
import { PlatformPage } from './pages/PlatformPage'
import { ReleasesPage } from './pages/ReleasesPage'
import { ReviewPage } from './pages/ReviewPage'
import { WorkspaceDetailPage } from './pages/WorkspaceDetailPage'
import { WorkspacesPage } from './pages/WorkspacesPage'

export const router = createBrowserRouter([
  {
    element: (
      <RequireAuth>
        <AppLayout />
      </RequireAuth>
    ),
    children: [
      { path: '/', element: <HomePage />, errorElement: <RouteError /> },
      { path: '/platform', element: <PlatformPage />, errorElement: <RouteError /> },
      {
        path: '/t/:tenantId',
        errorElement: <RouteError />,
        children: [
          { index: true, element: <DashboardPage /> },
          { path: 'workspaces', element: <WorkspacesPage /> },
          { path: 'workspaces/:workspaceId', element: <WorkspaceDetailPage /> },
          { path: 'automations', element: <AutomationsPage /> },
          { path: 'automations/:automationId', element: <AutomationDetailPage /> },
          {
            path: 'automations/:automationId/studio',
            // The Studio (React Flow and the editors) is loaded only when it is opened.
            hydrateFallbackElement: <Loading />,
            lazy: async () => ({ Component: (await import('./studio/StudioPage')).StudioPage }),
          },
          { path: 'executions', element: <ExecutionsPage /> },
          { path: 'executions/:executionId', element: <ExecutionDetailPage /> },
          { path: 'approvals', element: <ApprovalsPage /> },
          { path: 'reviews/:reviewId', element: <ReviewPage /> },
          { path: 'documents', element: <DocumentsPage /> },
          { path: 'documents/:documentId', element: <DocumentPage /> },
          { path: 'ai', element: <AiPage /> },
          { path: 'marketplace', element: <MarketplacePage /> },
          { path: 'migration', element: <MigrationPage /> },
          { path: 'migration/:migrationId', element: <MigrationProjectPage /> },
          { path: 'migration/:migrationId/bots/:botId', element: <MigrationBotPage /> },
          { path: 'queues', element: <QueuesPage /> },
          { path: 'queues/:queueId', element: <QueueDetailPage /> },
          { path: 'workers', element: <WorkersPage /> },
          { path: 'workers/:workerId', element: <WorkerDetailPage /> },
          { path: 'connections', element: <ConnectionsPage /> },
          { path: 'credentials', element: <CredentialsPage /> },
          { path: 'environments', element: <EnvironmentsPage /> },
          { path: 'releases', element: <ReleasesPage /> },
          { path: 'monitoring', element: <MonitoringPage /> },
          { path: 'insights', element: <InsightsPage /> },
          { path: 'governance', element: <GovernancePage /> },
          { path: 'access', element: <AccessPage /> },
          { path: 'audit', element: <AuditPage /> },
          { path: 'configuration', element: <ConfigurationPage /> },
          { path: 'notifications', element: <NotificationsPage /> },
        ],
      },
      { path: '*', element: <HomePage /> },
    ],
  },
])
