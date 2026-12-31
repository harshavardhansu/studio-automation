"""Sign-in, role-based access control and the gate in front of tenant data."""

import logging
from collections import defaultdict
from dataclasses import dataclass
from typing import Annotated, Any, NoReturn
from uuid import UUID

from fastapi import Path

from studio.identity.api import CurrentUser, CurrentUserProvider, Permission, WorkspaceScope
from studio.shared import telemetry
from studio.shared.audit import SYSTEM, Actor, AuditPublisher
from studio.shared.context import RequestScope, TenantContext, current_request
from studio.shared.db import Database, Row
from studio.shared.errors import ApiError, forbidden, not_found

log = logging.getLogger(__name__)


class CurrentUserService:
    """Maps an access token to a provisioned platform user.

    Access is by controlled provisioning only: a token is accepted if its issuer and subject are
    linked to a user, or if its *verified* email matches a provisioned user that is not linked yet
    (first sign-in). Anyone else is rejected, even with a valid token.
    """

    def __init__(self, db: Database, audit: AuditPublisher) -> None:
        self._db = db
        self._audit = audit

    def get(self) -> CurrentUser:
        scope = current_request()
        user = scope.cache.get(CurrentUserService) if scope else None
        if user is None:
            user = self.member(None)[0]
        assert isinstance(user, CurrentUser)
        return user

    def member(self, tenant_id: UUID | None) -> tuple[CurrentUser, Row]:
        """The user, and ``tenant_status`` and ``member_status`` for the tenant: every request about a tenant needs
        both, so the database is asked once."""
        scope = current_request()
        if scope is None or scope.claims is None:
            raise ApiError(401, "unauthenticated", "Unauthenticated", "Authentication is required.")
        # Users are resolved at platform scope, independent of any tenant being accessed.
        with TenantContext.run_as(None), self._db.tx(new=True):
            user, row = self._resolve(scope.claims, tenant_id)
        scope.cache[CurrentUserService] = user
        return user, row

    def _resolve(self, claims: dict[str, Any], tenant_id: UUID | None) -> tuple[CurrentUser, Row]:
        issuer, subject = claims["iss"], claims["sub"]
        user = self._find(issuer, subject, tenant_id) or self._link_on_first_sign_in(claims, issuer, subject,
                                                                                     tenant_id)
        if user["status"] == "DISABLED":
            raise _not_allowed("Your account is disabled.")
        self._record_sign_in(user, claims.get("sid"))
        return CurrentUser(user["id"], user["email"], user["display_name"], user["platform_admin"]), user

    def _find(self, issuer: str, subject: str, tenant_id: UUID | None) -> Row | None:
        return self._db.optional("""
            select u.id, u.email, u.display_name, u.status, u.platform_admin, u.session_ids,
                   t.status as tenant_status, m.status as member_status
              from app_user u
              left join tenant t on t.id = cast(:tenant as uuid)
              left join tenant_membership m on m.tenant_id = t.id and m.user_id = u.id
             where u.idp_issuer = :issuer and u.idp_subject = :subject""", issuer=issuer, subject=subject,
                                 tenant=tenant_id)

    def _link_on_first_sign_in(self, claims: dict[str, Any], issuer: str, subject: str, tenant_id: UUID | None) -> Row:
        email = claims.get("email")
        email = email.lower() if isinstance(email, str) else None
        if email is None or claims.get("email_verified") is not True:
            self._reject(email, "Token has no verified email")
        linked = self._db.execute("""
            update app_user
               set idp_issuer = :issuer, idp_subject = :subject,
                   status = case when status = 'PENDING' then 'ACTIVE' else status end,
                   updated_at = now(), version = version + 1
             where email = :email and idp_subject is null""", issuer=issuer, subject=subject, email=email)
        if not linked:
            self._reject(email, "No provisioned, unlinked user with this email")
        user = self._find(issuer, subject, tenant_id)
        assert user is not None
        self._audit.record_platform(Actor(user["id"], user["email"]), "USER_IDENTITY_LINKED", "user", user["id"],
                                    {"issuer": issuer})
        return user

    def _reject(self, email: str | None, reason: str) -> NoReturn:
        self._audit.record_independently(None, Actor(None, email or "unknown"), "SIGN_IN_REJECTED", "user", None,
                                         "DENIED", {"reason": reason})
        raise _not_allowed("Your account has not been provisioned for STUDIO AUTOMATION. "
                           "Ask an administrator for access.")

    def _record_sign_in(self, user: Row, session_id: str | None) -> None:
        if session_id is None or session_id in user["session_ids"]:
            return
        # The latest twenty: enough for one person's devices.
        updated = self._db.execute("""
            update app_user set session_ids = (array_prepend(cast(:sid as text), session_ids))[1:20],
                   last_sign_in_at = now()
             where id = :id and cast(:sid as text) <> all(session_ids)""", sid=session_id, id=user["id"])
        if updated:
            self._audit.record_platform(Actor(user["id"], user["email"]), "USER_SIGNED_IN", "user", user["id"])


def _not_allowed(detail: str) -> ApiError:
    return ApiError(403, "not-provisioned", "Access not granted", detail)


@dataclass(frozen=True)
class EffectivePermissions:
    tenant_wide: frozenset[str]
    by_workspace: dict[UUID, frozenset[str]]


class AccessControlService:
    """A user's effective permissions are the union of the roles assigned to them directly and to
    their groups; an assignment applies tenant-wide or to one workspace. Computed once per request."""

    def __init__(self, db: Database, current_user: CurrentUserProvider, audit: AuditPublisher) -> None:
        self._db = db
        self._current_user = current_user
        self._audit = audit

    def require(self, permission: Permission, workspace_id: UUID | None = None) -> None:
        if self.has(permission, workspace_id):
            return
        details = {"permission": permission.code}
        if workspace_id is not None:
            details["workspaceId"] = str(workspace_id)
        self._audit.record_independently(TenantContext.require(), self._current_user.get().actor, "ACCESS_DENIED",
                                         "permission", permission.code, "DENIED", details)
        where = "." if workspace_id is None else " for this workspace."
        raise forbidden(f"You do not have the '{permission.code}' permission{where}")

    def has(self, permission: Permission, workspace_id: UUID | None = None) -> bool:
        effective = self.effective()
        if permission.code in effective.tenant_wide:
            return True
        return (workspace_id is not None and permission.workspace_scoped
                and permission.code in effective.by_workspace.get(workspace_id, ()))

    def scope(self, permission: Permission) -> WorkspaceScope:
        effective = self.effective()
        if permission.code in effective.tenant_wide:
            return WorkspaceScope(True, frozenset())
        ids = {w for w, codes in effective.by_workspace.items() if permission.code in codes}
        return WorkspaceScope(False, frozenset(ids if permission.workspace_scoped else ()))

    def require_platform_admin(self) -> None:
        user = self._current_user.get()
        if not user.platform_admin:
            self._audit.record_independently(None, user.actor, "ACCESS_DENIED", "platform", None, "DENIED",
                                             {"permission": "platform:admin"})
            raise forbidden("Platform administrator rights are required.")

    def effective(self) -> EffectivePermissions:
        """The current user's effective permissions in the current tenant."""
        tenant_id = TenantContext.require()
        request = current_request() or RequestScope()
        key = (AccessControlService, tenant_id)
        if key not in request.cache:
            request.cache[key] = self._load(tenant_id, self._current_user.get().id)
        effective = request.cache[key]
        assert isinstance(effective, EffectivePermissions)
        return effective

    def _load(self, tenant_id: UUID, user_id: UUID) -> EffectivePermissions:
        granted: dict[UUID | None, set[str]] = defaultdict(set)
        for row in self._db.all("""
                select ra.workspace_id, rp.permission_code
                  from role_assignment ra
                  join role_permission rp on rp.role_id = ra.role_id
                 where ra.tenant_id = :tenant_id
                   and (ra.user_id = :user_id
                        or ra.group_id in (select gm.group_id from group_member gm
                                            where gm.tenant_id = :tenant_id and gm.user_id = :user_id))""",
                                tenant_id=tenant_id, user_id=user_id):
            granted[row["workspace_id"]].add(row["permission_code"])
        return EffectivePermissions(frozenset(granted[None]),
                                    {w: frozenset(codes) for w, codes in granted.items() if w is not None})


class TenantGate:
    """Gatekeeper for every ``/api/v1/tenants/{tenantId}/**`` request.

    Sets the request's tenant only after verifying that the tenant is active and the caller is an
    active member. Non-members get 404, so tenant identifiers cannot be probed. Platform
    administrators get no implicit tenant access.
    """

    def __init__(self, current_user: CurrentUserService, audit: AuditPublisher) -> None:
        self._current_user = current_user
        self._audit = audit

    def __call__(self, tenant: Annotated[str, Path(alias="tenantId", json_schema_extra={"format": "uuid"})]) -> None:
        try:
            tenant_id = UUID(tenant)
        except ValueError:
            raise not_found("Tenant") from None
        user, access = self._current_user.member(tenant_id)
        if access["member_status"] is None:
            self._audit.record_independently(None, user.actor, "TENANT_ACCESS_DENIED", "tenant", tenant_id, "DENIED",
                                             {"reason": "not a member"})
            raise not_found("Tenant")
        if access["tenant_status"] != "ACTIVE":
            raise forbidden("This tenant is suspended.")
        if access["member_status"] != "ACTIVE":
            self._audit.record_independently(tenant_id, user.actor, "TENANT_ACCESS_DENIED", "tenant", tenant_id,
                                             "DENIED", {"reason": "membership disabled"})
            raise forbidden("Your access to this tenant is disabled.")
        scope = current_request()
        assert scope is not None
        scope.tenant_id = tenant_id
        telemetry.annotate(tenant_id=str(tenant_id), user_id=str(user.id))


def bootstrap_platform_admin(db: Database, audit: AuditPublisher, email: str) -> None:
    """Provisions the first platform administrator of an empty installation as a pending user, who
    becomes active by signing in with that verified email. Does nothing once one exists."""
    email = email.strip().lower()
    if not email:
        return
    with db.tx():
        if db.scalar("select exists (select 1 from app_user where platform_admin)"):
            return
        user_id = db.scalar("""
            insert into app_user (email, display_name, platform_admin) values (:email, 'Platform Administrator', true)
            on conflict (email) do update set platform_admin = true, updated_at = now(), version = app_user.version + 1
            returning id""", email=email)
        audit.record_platform(SYSTEM, "PLATFORM_ADMIN_BOOTSTRAPPED", "user", user_id, {"email": email})
    log.info("Provisioned initial platform administrator %s", email)
