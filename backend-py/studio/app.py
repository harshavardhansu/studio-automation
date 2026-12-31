"""Assembles the application: every service is created here, once, with explicit dependencies."""

import json
import logging
import os
import signal
import threading
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID

import psycopg
from anyio import to_thread
from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from psycopg_pool import PoolTimeout

from studio import __version__, audit, configuration, notification
from studio.assistants import web as assistants_web
from studio.assistants.internal.service import AssistantService
from studio.connections import web as connections_web
from studio.connections.internal.connections import ConnectionService
from studio.connectors.extensions import load as load_extensions
from studio.controlcenter import web as controlcenter_web
from studio.controlcenter.internal.author import AuthorService
from studio.controlcenter.internal.automations import AutomationService, DashboardService
from studio.controlcenter.internal.directory import AutomationDirectoryService
from studio.controlcenter.internal.environments import EnvironmentService
from studio.controlcenter.internal.releases import ReleaseService
from studio.controlcenter.internal.studio import StudioService
from studio.controlcenter.internal.workspaces import WorkspaceService
from studio.documents import web as documents_web
from studio.documents.internal.documents import DocumentService
from studio.documents.internal.kinds import KindService
from studio.identity import Permission, TenantCreated
from studio.identity import web as identity_web
from studio.identity.internal.access import (
    AccessControlService,
    CurrentUserService,
    TenantGate,
    bootstrap_platform_admin,
)
from studio.identity.internal.administration import GroupService, MemberService, RoleService, TenantAdministration
from studio.identity.internal.directory import DirectoryService
from studio.identity.internal.reviews import AccessReviewService
from studio.insights import web as insights_web
from studio.insights.internal.assumptions import AssumptionService
from studio.insights.internal.figures import FigureService
from studio.migration import web as migration_web
from studio.migration.internal.equivalence import EquivalenceService
from studio.migration.internal.projects import MigrationService
from studio.operations import web as operations_web
from studio.operations.internal.alerts import AlertService
from studio.operations.internal.checks import Checks
from studio.operations.internal.levels import ServiceLevels
from studio.operations.internal.package import EvidencePackages
from studio.operations.internal.retention import RetentionService
from studio.operations.internal.status import StatusService
from studio.orchestration import web as orchestration_web
from studio.orchestration import worker_web
from studio.orchestration.internal.advancer import Advancer
from studio.orchestration.internal.approvals import ApprovalService
from studio.orchestration.internal.archive import ExecutionArchiveService
from studio.orchestration.internal.engine import Engine, new_node_id
from studio.orchestration.internal.executions import ExecutionService
from studio.orchestration.internal.factory import ExecutionFactory
from studio.orchestration.internal.host import Services
from studio.orchestration.internal.lifecycle import Clock, ExecutionLifecycle, system_clock
from studio.orchestration.internal.queues import QueueService
from studio.orchestration.internal.releases import ReleaseFollower
from studio.orchestration.internal.tasks import EngineTasks
from studio.orchestration.internal.triggers import TriggerService
from studio.orchestration.internal.worker_tasks import WorkerTasks
from studio.packages import web as packages_web
from studio.packages.internal.service import PackageService
from studio.secrets import web as secrets_web
from studio.secrets.internal.credentials import CredentialService
from studio.secrets.internal.vault import VaultSecretStore
from studio.shared import errors, telemetry
from studio.shared.audit import AuditPublisher
from studio.shared.db import Database, conninfo
from studio.shared.events import EventBus
from studio.shared.limits import LimitMiddleware
from studio.shared.migrations import load, migrate
from studio.shared.security import AuthenticationMiddleware, TokenVerifier
from studio.shared.settings import Settings
from studio.workforce import web as workforce_web
from studio.workforce.internal.workers import WorkerService

log = logging.getLogger(__name__)


class Platform:
    """The application's services and its web application."""

    def __init__(self, settings: Settings, verifier: TokenVerifier | None = None, clock: Clock = system_clock) -> None:
        self.settings = settings
        self.closing: Callable[[], None] = lambda: None
        self.ending = threading.Event()  # somebody asked this process to end
        self.db = db = Database(settings.db_url, settings.db_app_username, settings.db_app_password,
                                settings.db_pool_size)
        self.events = events = EventBus()
        self.audit = publisher = AuditPublisher(db, events)
        self.audit_log = audit.AuditLog(db, events)
        self.current_user = user = CurrentUserService(db, publisher)
        self.access = access = AccessControlService(db, user, publisher)
        notification.NotificationProducer(db, events)

        # Signing in happens before any endpoint opens a transaction (see Database).
        platform_api = APIRouter(prefix="/api/v1", dependencies=[Depends(self._sign_in)])
        tenant_api = APIRouter(prefix="/api/v1/tenants/{tenantId}",
                               dependencies=[Depends(TenantGate(user, publisher))])

        identity_web.platform_routes(platform_api, db, user,
                                     TenantAdministration(db, access, user, publisher, events))
        identity_web.tenant_routes(tenant_api, access, MemberService(db, access, user, publisher, events),
                                   GroupService(db, access, user, publisher),
                                   RoleService(db, access, user, publisher, events))
        identity_web.review_routes(tenant_api, AccessReviewService(db, clock, access, user, publisher))
        audit.platform_routes(platform_api, self.audit_log, access)
        audit.tenant_routes(tenant_api, self.audit_log, access, user, publisher)
        configuration.tenant_routes(tenant_api,
                                    configuration.ConfigurationService(db, access, user, publisher))
        notification.tenant_routes(tenant_api, db, user)
        workspaces = WorkspaceService(db, access, user, publisher)
        automations = AutomationService(db, access, user, publisher, workspaces)
        self.directory = directory = DirectoryService(db)
        automation_directory = AutomationDirectoryService(db)
        releases = ReleaseService(db, clock, access, user, directory, automation_directory, publisher, events)
        controlcenter_web.tenant_routes(tenant_api, DashboardService(db, access), workspaces, EnvironmentService(
            db, access, user, publisher, directory, releases, events), automations)
        controlcenter_web.release_routes(tenant_api, releases)
        lookup = configuration.ConfigurationLookup(db)
        studio = StudioService(db, access, user, publisher, automations, lookup, directory)
        controlcenter_web.studio_routes(tenant_api, studio)

        node_id = new_node_id()
        tasks = EngineTasks(db)
        ReleaseFollower(db, clock, tasks, events)
        lifecycle = ExecutionLifecycle(db, clock, tasks, publisher, events, automation_directory)
        self._vault = VaultSecretStore(settings.vault)
        self.credentials = credentials = CredentialService(db, self._vault, clock, access, user, publisher,
                                                           automation_directory)
        secrets_web.tenant_routes(tenant_api, credentials)
        connections = ConnectionService(db, clock, access, user, publisher, events, automation_directory, credentials)
        connections_web.tenant_routes(tenant_api, connections)
        documents = DocumentService(db, clock, access, user, publisher)
        documents_web.tenant_routes(tenant_api, documents, KindService(db, clock, access, user, publisher))
        factory = ExecutionFactory(db, lifecycle, tasks, automation_directory, lookup, directory, directory,
                                   credentials, connections, documents, publisher, settings.limits.open_executions)
        queues = QueueService(db, access, user, publisher, automation_directory, factory, lifecycle, tasks, events)
        triggers = TriggerService(db, access, user, directory, publisher, automation_directory, factory, lifecycle,
                                  tasks, events, settings.engine.misfire_grace)
        advancer = Advancer(db, lifecycle, factory, tasks, automation_directory, directory, events,
                            Services(connections, documents), settings.engine.max_attempts)
        self.workers = workers = WorkerService(db, clock, access, user, publisher, settings.workforce)
        worker_tasks = WorkerTasks(db, lifecycle, tasks, workers, credentials, connections, documents, access,
                                   settings.workforce.task_lease)
        # Half the connections stay free for requests.
        self.executions = executions = ExecutionService(db, access, user, publisher, automation_directory, factory,
                                                        lifecycle, tasks)
        levels = ServiceLevels(db, clock, access, user, automation_directory, publisher)
        alerts = AlertService(db, clock, access, user, directory, directory, automation_directory, executions,
                              Checks(db, levels, self.audit_log.check_part), publisher, events)
        retention = RetentionService(db, clock, access, user, publisher)
        operations_web.tenant_routes(tenant_api, alerts, levels, retention, EvidencePackages(
            db, clock, user, ExecutionArchiveService(executions, worker_tasks), self._history_of_execution, publisher))
        operations_web.platform_routes(platform_api, StatusService(db, clock, access, settings.engine.node_timeout,
                                                                   self._vault.state))

        assumptions = AssumptionService(db, clock, access, user, automation_directory, publisher)
        insights_web.tenant_routes(tenant_api, FigureService(db, clock, access, assumptions), assumptions)

        def watch(event: TenantCreated) -> None:
            tasks.schedule("MONITOR", event.tenant_id, event.tenant_id, clock(), 10)
            tasks.schedule("RETENTION", event.tenant_id, event.tenant_id, clock(), 5)

        events.subscribe(TenantCreated, watch)
        self.engine = Engine(db, tasks, clock, settings.engine, {
            "ADVANCE": lambda execution_id: advancer.run(execution_id, node_id),
            "TIMEOUT": advancer.timeout,
            "DISPATCH_QUEUE": queues.dispatch,
            "FIRE_TRIGGER": triggers.fire,
            "WORKER_LEASE": worker_tasks.check_lease,
            "MONITOR": lambda tenant_id: tasks.schedule("MONITOR", tenant_id, tenant_id, alerts.watch(), 10),
            "RETENTION": lambda tenant_id: tasks.schedule("RETENTION", tenant_id, tenant_id, retention.apply(), 5),
        }, advancer.failed, node_id, max(1, settings.db_pool_size // 2))
        assistants = AssistantService(db, clock, access, user, publisher, connections, credentials,
                                      automation_directory, executions, directory, documents)
        worker_tasks.questions = assistants
        assistants_web.tenant_routes(tenant_api, assistants)
        author = AuthorService(db, automations, studio, automation_directory)
        migrations = MigrationService(db, clock, access, user, publisher, author, automation_directory, connections,
                                      credentials)
        self.packages = PackageService(db, clock, access, user, author, automation_directory,
                                       self._vault, publisher)
        packages_web.tenant_routes(tenant_api, self.packages)
        migration_web.tenant_routes(tenant_api, migrations, EquivalenceService(
            db, clock, user, migrations, automation_directory, executions, events))
        orchestration_web.tenant_routes(
            tenant_api, executions,
            ApprovalService(db, user, directory, automation_directory, lifecycle, tasks, documents, publisher,
                            events), queues,
            triggers)

        # Workers sign in with their own credentials; only registration works without.
        registration_api = APIRouter(prefix="/api/v1/worker")
        worker_api = APIRouter(prefix="/api/v1/worker", dependencies=[Depends(self._worker_sign_in)])
        workforce_web.registration_routes(registration_api, workers)
        workforce_web.tenant_routes(tenant_api, workers)
        worker_web.worker_routes(worker_api, worker_tasks, workers, self.ending)
        worker_web.tenant_routes(tenant_api, worker_tasks)
        connections_web.worker_routes(worker_api, connections, workers)
        assistants_web.worker_routes(worker_api, assistants, workers)

        self.web = web = FastAPI(title="STUDIO AUTOMATION", version=__version__, lifespan=self._lifespan,
                                 openapi_url="/api/openapi.json" if settings.api_docs else None,
                                 docs_url="/api/docs" if settings.api_docs else None, redoc_url=None,
                                 responses=errors.REFUSED,
                                 telemetry=telemetry.FASTAPI)
        errors.install(web)
        web.include_router(self._health())
        web.include_router(platform_api)
        web.include_router(tenant_api)
        web.include_router(registration_api)
        web.include_router(worker_api)
        web.add_middleware(LimitMiddleware, per_minute=settings.limits.per_minute, burst=settings.limits.burst)
        web.add_middleware(AuthenticationMiddleware,
                           verifier=verifier or TokenVerifier(
                               settings.oidc_issuer, settings.oidc_audience, discovery=settings.oidc_discovery))

    def _history_of_execution(self, execution_id: UUID) -> list[dict[str, Any]] | None:
        if not self.access.has(Permission.AUDIT_READ):
            return None
        return [{**e, "details": json.loads(e["details"])} for e in self.audit_log.export(
            resource_type="execution", resource_id=str(execution_id))]

    def _sign_in(self) -> None:
        self.current_user.get()

    def _worker_sign_in(self, request: Request) -> None:
        self.workers.sign_in(request.headers.get("authorization"))

    def start(self) -> None:
        s = self.settings
        self.db.schema_version = max(load(s.migrations_dir), key=lambda m: m.order).version
        if s.db_migration_password:
            applied = migrate(conninfo(s.db_url, s.db_migration_username, s.db_migration_password), s.migrations_dir)
            log.info("Database schema is current (%d migrations applied now)", applied)
        self.db.open()
        self.db.verify_schema()
        self.db.verify_restricted_role()
        bootstrap_platform_admin(self.db, self.audit, s.bootstrap_platform_admin_email)
        self.engine.start()

    def stop(self) -> None:
        self.engine.stop()
        self._vault.close()
        self.db.close()
        self.closing()

    @asynccontextmanager
    async def _lifespan(self, _: FastAPI) -> AsyncIterator[None]:
        self._notice_the_end()
        await to_thread.run_sync(self.start)
        try:
            yield
        finally:
            await to_thread.run_sync(self.stop)

    def _notice_the_end(self) -> None:
        """A server ends when all its requests are answered. Workers that wait for a task are told at once, or they
        would keep it from ending for up to 25 seconds."""
        if threading.current_thread() is not threading.main_thread():
            return  # part of another program, such as a test
        for number in (signal.SIGTERM, signal.SIGINT):
            before = signal.getsignal(number)

            def noticed(n: int, frame: Any, before: Any = before) -> None:
                self.ending.set()
                if callable(before):
                    before(n, frame)

            signal.signal(number, noticed)

    def _health(self) -> APIRouter:
        router = APIRouter(prefix="/actuator", include_in_schema=False)

        @router.get("/health/liveness")
        def liveness() -> dict[str, str]:
            return {"status": "UP"}

        @router.get("/health")
        @router.get("/health/readiness")
        def readiness() -> JSONResponse:
            try:
                self.db.scalar("select 1")
            except (psycopg.Error, PoolTimeout):
                log.exception("The database is unreachable")
                return JSONResponse({"status": "DOWN"}, 503)
            return JSONResponse({"status": "UP"})

        @router.get("/info")
        def info() -> dict[str, dict[str, str]]:
            return {"build": {"name": "studio-automation-platform", "version": __version__}}

        return router


def create_app() -> FastAPI:
    """Entry point for the server: ``uvicorn --factory studio.app:create_app``."""
    telemetry.configure_logs(os.environ.get("STUDIO_LOG_FORMAT", "text"))
    settings = Settings.from_env()
    if settings.extensions_dir:
        load_extensions(settings.extensions_dir, __version__)
    platform = Platform(settings)
    platform.closing = telemetry.configure(__version__)
    return platform.web
