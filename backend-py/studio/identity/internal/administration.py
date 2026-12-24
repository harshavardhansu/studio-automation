"""Members, groups, roles, and platform-level administration of organizations and tenants."""

from uuid import UUID

from psycopg.errors import UniqueViolation

from studio.identity.api import (
    AccessControl,
    CurrentUserProvider,
    MemberAdded,
    Permission,
    RoleAssigned,
    TenantCreated,
)
from studio.shared.audit import AuditPublisher
from studio.shared.context import TenantContext
from studio.shared.db import Database
from studio.shared.errors import bad_request, conflict, forbidden, not_found, stale_version
from studio.shared.events import EventBus
from studio.shared.models import ApiModel, Page, Timestamp, safe_paging

TENANT_ADMIN_ROLE = UUID("00000000-0000-7000-8000-000000000001")


def ensure_user(db: Database, email: str, display_name: str) -> UUID:
    """The id of the user with this email, provisioning a PENDING user if there is none. An
    existing user keeps its display name."""
    user_id: UUID = db.scalar("""
        with inserted as (
            insert into app_user (email, display_name) values (:email, :name)
            on conflict (email) do nothing
            returning id)
        select id from inserted
        union all
        select id from app_user where email = :email
        limit 1""", email=email.strip().lower(), name=display_name.strip())
    return user_id


def ensure_administrator_remains(db: Database, *, disabled_user: UUID | None = None,
                                 removed_assignment: UUID | None = None, removed_group: UUID | None = None,
                                 removed_group_member: tuple[UUID, UUID] | None = None) -> None:
    """Prevents a tenant from being locked out: rejects the described change if no other active,
    tenant-wide Tenant Administrator would remain."""
    group, member = removed_group_member or (None, None)
    remaining = db.scalar("""
        select count(distinct m.user_id)
          from tenant_membership m
          join app_user u on u.id = m.user_id
         where m.tenant_id = :t
           and m.status = 'ACTIVE' and u.status <> 'DISABLED'
           and m.user_id is distinct from cast(:disabled_user as uuid)
           and exists (
               select 1 from role_assignment ra
                where ra.tenant_id = :t and ra.role_id = :admin_role and ra.workspace_id is null
                  and ra.id is distinct from cast(:removed_assignment as uuid)
                  and (ra.user_id = m.user_id
                       or (ra.group_id is distinct from cast(:removed_group as uuid)
                           and exists (select 1 from group_member gm
                                        where gm.tenant_id = :t and gm.group_id = ra.group_id
                                          and gm.user_id = m.user_id
                                          and (gm.group_id, gm.user_id) is distinct from
                                              (cast(:gm_group as uuid), cast(:gm_user as uuid))))))""",
                          t=TenantContext.require(), admin_role=TENANT_ADMIN_ROLE, disabled_user=disabled_user,
                          removed_assignment=removed_assignment, removed_group=removed_group, gm_group=group,
                          gm_user=member)
    if remaining == 0:
        raise conflict("This change would leave the tenant without an active Tenant Administrator.")


class MemberView(ApiModel):
    user_id: UUID
    email: str
    display_name: str
    user_status: str
    membership_status: str
    last_sign_in_at: Timestamp | None
    member_since: Timestamp


_MEMBER = """
    select u.id as user_id, u.email, u.display_name, u.status as user_status, m.status as membership_status,
           u.last_sign_in_at, m.created_at as member_since
      from tenant_membership m join app_user u on u.id = m.user_id
     where m.tenant_id = :t"""


class MemberService:
    """Tenant membership: who may access the current tenant."""

    def __init__(self, db: Database, access: AccessControl, current_user: CurrentUserProvider, audit: AuditPublisher,
                 events: EventBus) -> None:
        self._db = db
        self._access = access
        self._current_user = current_user
        self._audit = audit
        self._events = events

    def list(self, query: str | None, page: int, size: int) -> Page[MemberView]:
        with self._db.tx(readonly=True):
            self._access.require(Permission.USER_READ)
            page, size = safe_paging(page, size)
            sql = _MEMBER + " and (u.email like :q or lower(u.display_name) like :q)"
            params = {"t": TenantContext.require(), "q": f"%{(query or '').strip().lower()}%"}
            total = self._db.scalar(f"select count(*) from ({sql}) x", **params)
            rows = self._db.all(sql + " order by u.display_name limit :limit offset :offset",
                                limit=size, offset=page * size, **params)
            return Page(items=[MemberView(**r) for r in rows], page=page, size=size, total_items=total)

    def add(self, email: str, display_name: str) -> MemberView:
        with self._db.tx():
            self._access.require(Permission.USER_MANAGE)
            actor = self._current_user.get()
            tenant_id = TenantContext.require()
            user_id = ensure_user(self._db, email, display_name)
            try:
                self._db.execute("insert into tenant_membership (tenant_id, user_id, created_by) values (:t, :u, :by)",
                                 t=tenant_id, u=user_id, by=actor.id)
            except UniqueViolation:
                raise conflict("This user is already a member of the tenant.") from None
            member = self._get(user_id)
            self._audit.record(actor.actor, "MEMBER_ADDED", "user", user_id, {"email": member.email})
            tenant_name = self._db.scalar("select name from tenant where id = :t", t=tenant_id)
            self._events.publish(MemberAdded(tenant_id, tenant_name, user_id, actor.email))
            return member

    def set_status(self, user_id: UUID, status: str) -> MemberView:
        with self._db.tx():
            self._access.require(Permission.USER_MANAGE)
            actor = self._current_user.get()
            self._get(user_id)
            if status == "DISABLED":
                if actor.id == user_id:
                    raise conflict("You cannot disable your own access.")
                ensure_administrator_remains(self._db, disabled_user=user_id)
            self._db.execute("""
                update tenant_membership set status = :s, updated_at = now() where tenant_id = :t and user_id = :u""",
                             s=status, t=TenantContext.require(), u=user_id)
            self._audit.record(actor.actor, "MEMBER_DISABLED" if status == "DISABLED" else "MEMBER_ENABLED", "user",
                               user_id)
            return self._get(user_id)

    def _get(self, user_id: UUID) -> MemberView:
        row = self._db.optional(_MEMBER + " and u.id = :u", t=TenantContext.require(), u=user_id)
        if row is None:
            raise not_found("Member")
        return MemberView(**row)


class GroupView(ApiModel):
    id: UUID
    name: str
    description: str
    member_count: int
    created_at: Timestamp


class GroupMemberView(ApiModel):
    user_id: UUID
    email: str
    display_name: str


_GROUP = """
    select g.id, g.name, g.description, g.created_at,
           (select count(*) from group_member gm where gm.group_id = g.id) as member_count
      from user_group g"""


class GroupService:
    """User groups in the current tenant. Roles assigned to a group apply to all its members."""

    def __init__(self, db: Database, access: AccessControl, current_user: CurrentUserProvider,
                 audit: AuditPublisher) -> None:
        self._db = db
        self._access = access
        self._current_user = current_user
        self._audit = audit

    def groups(self) -> list[GroupView]:
        with self._db.tx(readonly=True):
            self._access.require(Permission.USER_READ)
            rows = self._db.all(_GROUP + " where g.tenant_id = :t order by g.name", t=TenantContext.require())
            return [GroupView(**r) for r in rows]

    def create(self, name: str, description: str | None) -> GroupView:
        with self._db.tx():
            self._access.require(Permission.USER_MANAGE)
            name = name.strip()
            try:
                group_id = self._db.scalar(
                    "insert into user_group (tenant_id, name, description) values (:t, :n, :d) returning id",
                    t=TenantContext.require(), n=name, d=(description or "").strip())
            except UniqueViolation:
                raise conflict("A group with this name already exists.") from None
            self._audit.record(self._current_user.get().actor, "GROUP_CREATED", "group", group_id, {"name": name})
            return self._get(group_id)

    def delete(self, group_id: UUID) -> None:
        with self._db.tx():
            self._access.require(Permission.USER_MANAGE)
            group = self._get(group_id)
            ensure_administrator_remains(self._db, removed_group=group_id)
            self._db.execute("delete from user_group where id = :id", id=group_id)
            self._audit.record(self._current_user.get().actor, "GROUP_DELETED", "group", group_id,
                               {"name": group.name})

    def members(self, group_id: UUID) -> list[GroupMemberView]:
        with self._db.tx(readonly=True):
            self._access.require(Permission.USER_READ)
            self._get(group_id)
            rows = self._db.all("""
                select u.id as user_id, u.email, u.display_name
                  from group_member gm join app_user u on u.id = gm.user_id
                 where gm.group_id = :g order by u.display_name""", g=group_id)
            return [GroupMemberView(**r) for r in rows]

    def add_member(self, group_id: UUID, user_id: UUID) -> None:
        with self._db.tx():
            self._access.require(Permission.USER_MANAGE)
            self._get(group_id)
            inserted = self._db.execute("""
                insert into group_member (tenant_id, group_id, user_id) values (:t, :g, :u)
                on conflict do nothing""", t=TenantContext.require(), g=group_id, u=user_id)
            if inserted:
                self._audit.record(self._current_user.get().actor, "GROUP_MEMBER_ADDED", "group", group_id,
                                   {"userId": str(user_id)})

    def remove_member(self, group_id: UUID, user_id: UUID) -> None:
        with self._db.tx():
            self._access.require(Permission.USER_MANAGE)
            self._get(group_id)
            ensure_administrator_remains(self._db, removed_group_member=(group_id, user_id))
            if not self._db.execute("delete from group_member where group_id = :g and user_id = :u",
                                    g=group_id, u=user_id):
                raise not_found("Group member")
            self._audit.record(self._current_user.get().actor, "GROUP_MEMBER_REMOVED", "group", group_id,
                               {"userId": str(user_id)})

    def _get(self, group_id: UUID) -> GroupView:
        row = self._db.optional(_GROUP + " where g.id = :id", id=group_id)
        if row is None:
            raise not_found("Group")
        return GroupView(**row)


class PermissionView(ApiModel):
    code: str
    description: str
    workspace_scoped: bool


class RoleView(ApiModel):
    id: UUID
    name: str
    description: str
    system: bool
    permissions: list[str]
    version: int


class AssignmentView(ApiModel):
    id: UUID
    role_id: UUID
    role_name: str
    user_id: UUID | None
    user_email: str | None
    group_id: UUID | None
    group_name: str | None
    workspace_id: UUID | None
    created_at: Timestamp


_ROLE = """
    select r.id, r.name, r.description, r.tenant_id is null as system, r.version,
           coalesce(array_agg(rp.permission_code order by rp.permission_code)
                    filter (where rp.permission_code is not null), '{}') as permissions
      from role r left join role_permission rp on rp.role_id = r.id"""

_ASSIGNMENT = """
    select ra.id, ra.role_id, r.name as role_name, ra.user_id, u.email as user_email, ra.group_id,
           g.name as group_name, ra.workspace_id, ra.created_at
      from role_assignment ra
      join role r on r.id = ra.role_id
      left join app_user u on u.id = ra.user_id
      left join user_group g on g.id = ra.group_id
     where ra.tenant_id = :t"""


class RoleService:
    """Roles, the permission catalog and role assignments in the current tenant."""

    def __init__(self, db: Database, access: AccessControl, current_user: CurrentUserProvider, audit: AuditPublisher,
                 events: EventBus) -> None:
        self._db = db
        self._access = access
        self._current_user = current_user
        self._audit = audit
        self._events = events

    def permission_catalog(self) -> list[PermissionView]:
        with self._db.tx(readonly=True):
            self._access.require(Permission.ROLE_READ)
            return [PermissionView(**r, workspace_scoped=Permission.from_code(r["code"]).workspace_scoped)
                    for r in self._db.all("select code, description from permission order by code")]

    def roles(self) -> list[RoleView]:
        with self._db.tx(readonly=True):
            self._access.require(Permission.ROLE_READ)
            return [RoleView(**r) for r in
                    self._db.all(_ROLE + " group by r.id order by r.tenant_id is not null, r.name")]

    def create(self, name: str, description: str | None, permissions: list[str]) -> RoleView:
        with self._db.tx():
            self._access.require(Permission.ROLE_MANAGE)
            codes = _valid_codes(permissions)
            name = name.strip()
            try:
                role_id = self._db.scalar(
                    "insert into role (tenant_id, name, description) values (:t, :n, :d) returning id",
                    t=TenantContext.require(), n=name, d=(description or "").strip())
            except UniqueViolation:
                raise conflict("A role with this name already exists.") from None
            self._insert_permissions(role_id, codes)
            self._audit.record(self._current_user.get().actor, "ROLE_CREATED", "role", role_id,
                               {"name": name, "permissions": codes})
            return self._role(role_id)

    def update(self, role_id: UUID, name: str, description: str | None, permissions: list[str],
               version: int) -> RoleView:
        with self._db.tx():
            self._access.require(Permission.ROLE_MANAGE)
            existing = self._role(role_id)
            if existing.system:
                raise forbidden("Built-in roles cannot be changed.")
            codes = _valid_codes(permissions)
            name = name.strip()
            try:
                updated = self._db.execute("""
                    update role set name = :n, description = :d, updated_at = now(), version = version + 1
                     where id = :id and version = :v""", n=name, d=(description or "").strip(), id=role_id, v=version)
            except UniqueViolation:
                raise conflict("A role with this name already exists.") from None
            if not updated:
                raise stale_version("Role")
            self._db.execute("delete from role_permission where role_id = :id", id=role_id)
            self._insert_permissions(role_id, codes)
            self._audit.record(self._current_user.get().actor, "ROLE_UPDATED", "role", role_id,
                               {"name": name, "permissions": codes, "previousPermissions": existing.permissions})
            return self._role(role_id)

    def delete(self, role_id: UUID) -> None:
        with self._db.tx():
            self._access.require(Permission.ROLE_MANAGE)
            existing = self._role(role_id)
            if existing.system:
                raise forbidden("Built-in roles cannot be deleted.")
            if self._db.scalar("select exists (select 1 from role_assignment where role_id = :id)", id=role_id):
                raise conflict("Remove this role's assignments before deleting it.")
            self._db.execute("delete from role where id = :id", id=role_id)
            self._audit.record(self._current_user.get().actor, "ROLE_DELETED", "role", role_id,
                               {"name": existing.name})

    def assignments(self) -> list[AssignmentView]:
        with self._db.tx(readonly=True):
            self._access.require(Permission.ROLE_READ)
            return [AssignmentView(**r) for r in
                    self._db.all(_ASSIGNMENT + " order by r.name, u.email, g.name", t=TenantContext.require())]

    def assign(self, role_id: UUID, user_id: UUID | None, group_id: UUID | None,
               workspace_id: UUID | None) -> AssignmentView:
        """A workspace-scoped assignment grants only the role's workspace-level permissions; its
        tenant-level permissions take effect only when it is assigned tenant-wide."""
        with self._db.tx():
            self._access.require(Permission.ROLE_MANAGE)
            if (user_id is None) == (group_id is None):
                raise bad_request("Assign a role to exactly one user or one group.")
            role = self._role(role_id)
            tenant_id = TenantContext.require()
            actor = self._current_user.get()
            try:
                assignment_id = self._db.scalar("""
                    insert into role_assignment (tenant_id, role_id, user_id, group_id, workspace_id, created_by)
                    values (:t, :r, :u, :g, :w, :by) returning id""",
                                                t=tenant_id, r=role_id, u=user_id, g=group_id, w=workspace_id,
                                                by=actor.id)
            except UniqueViolation:
                raise conflict("This role is already assigned with the same scope.") from None
            view = self._assignment(assignment_id)
            ids = {"userId": user_id, "groupId": group_id, "workspaceId": workspace_id}
            self._audit.record(actor.actor, "ROLE_ASSIGNED", "role_assignment", assignment_id,
                               {"role": role.name, **{k: str(v) for k, v in ids.items() if v is not None}})
            affected = [user_id] if user_id is not None else self._db.scalars(
                "select user_id from group_member where group_id = :g", g=group_id)
            self._events.publish(RoleAssigned(tenant_id, assignment_id, role.name, workspace_id, affected,
                                              actor.email))
            return view

    def unassign(self, assignment_id: UUID) -> None:
        with self._db.tx():
            self._access.require(Permission.ROLE_MANAGE)
            existing = self._assignment(assignment_id)
            ensure_administrator_remains(self._db, removed_assignment=assignment_id)
            self._db.execute("delete from role_assignment where id = :id", id=assignment_id)
            self._audit.record(self._current_user.get().actor, "ROLE_UNASSIGNED", "role_assignment", assignment_id,
                               {"role": existing.role_name})

    def _assignment(self, assignment_id: UUID) -> AssignmentView:
        row = self._db.optional(_ASSIGNMENT + " and ra.id = :id", t=TenantContext.require(), id=assignment_id)
        if row is None:
            raise not_found("Role assignment")
        return AssignmentView(**row)

    def _role(self, role_id: UUID) -> RoleView:
        row = self._db.optional(_ROLE + " where r.id = :id group by r.id", id=role_id)
        if row is None:
            raise not_found("Role")
        return RoleView(**row)

    def _insert_permissions(self, role_id: UUID, codes: list[str]) -> None:
        for code in codes:
            self._db.execute("insert into role_permission (role_id, permission_code) values (:r, :c)",
                             r=role_id, c=code)


def _valid_codes(permissions: list[str]) -> list[str]:
    codes: dict[str, None] = {}
    for code in permissions:
        try:
            codes[Permission.from_code(code).code] = None
        except ValueError:
            raise bad_request(f"Unknown permission: {code}") from None
    if not codes:
        raise bad_request("A role needs at least one permission.")
    return list(codes)


class OrganizationView(ApiModel):
    id: UUID
    name: str
    slug: str
    status: str
    created_at: Timestamp
    tenant_count: int


class TenantView(ApiModel):
    id: UUID
    organization_id: UUID
    organization_name: str
    name: str
    slug: str
    status: str
    created_at: Timestamp
    member_count: int
    version: int


_ORGANIZATION = """
    select o.id, o.name, o.slug, o.status, o.created_at,
           (select count(*) from tenant t where t.organization_id = o.id) as tenant_count
      from organization o"""

_TENANT = """
    select t.id, t.organization_id, o.name as organization_name, t.name, t.slug, t.status, t.created_at, t.version,
           (select count(*) from tenant_membership m where m.tenant_id = t.id) as member_count
      from tenant t join organization o on o.id = t.organization_id"""


class TenantAdministration:
    """Organizations and tenants. Platform administrators only."""

    def __init__(self, db: Database, access: AccessControl, current_user: CurrentUserProvider, audit: AuditPublisher,
                 events: EventBus) -> None:
        self._db = db
        self._access = access
        self._current_user = current_user
        self._audit = audit
        self._events = events

    def organizations(self) -> list[OrganizationView]:
        with self._db.tx(readonly=True):
            self._access.require_platform_admin()
            return [OrganizationView(**r) for r in self._db.all(_ORGANIZATION + " order by o.name")]

    def create_organization(self, name: str, slug: str) -> OrganizationView:
        with self._db.tx():
            self._access.require_platform_admin()
            name = name.strip()
            org_id = self._db.scalar("insert into organization (name, slug) values (:n, :s) returning id",
                                     n=name, s=slug)
            self._audit.record_platform(self._current_user.get().actor, "ORGANIZATION_CREATED", "organization",
                                        org_id, {"name": name, "slug": slug})
            return OrganizationView(**self._db.one(_ORGANIZATION + " where o.id = :id", id=org_id))

    def tenants(self) -> list[TenantView]:
        with self._db.tx(readonly=True):
            self._access.require_platform_admin()
            return [TenantView(**r) for r in self._db.all(_TENANT + " order by o.name, t.name")]

    def create_tenant(self, organization_id: UUID, name: str, slug: str, admin_email: str,
                      admin_display_name: str) -> TenantView:
        """Creates a tenant and provisions its first Tenant Administrator. The platform's and the
        tenant's audit entries are written in the same transaction as the tenant itself."""
        with self._db.tx():
            self._access.require_platform_admin()
            actor = self._current_user.get()
            name = name.strip()
            tenant_id: UUID = self._db.scalar(
                "insert into tenant (organization_id, name, slug) values (:o, :n, :s) returning id",
                o=organization_id, n=name, s=slug)
            self._audit.record_platform(actor.actor, "TENANT_CREATED", "tenant", tenant_id,
                                        {"name": name, "slug": slug, "organizationId": str(organization_id)})
            email = admin_email.strip().lower()
            admin_id = ensure_user(self._db, email, admin_display_name)
            self._db.execute("insert into tenant_membership (tenant_id, user_id, created_by) values (:t, :u, :by)",
                             t=tenant_id, u=admin_id, by=actor.id)
            # Switch this transaction to the new tenant for its row-level-security protected rows.
            self._db.scalar("select set_config('app.tenant_id', :t, true)", t=str(tenant_id))
            with TenantContext.run_as(tenant_id):
                assignment_id: UUID = self._db.scalar("""
                    insert into role_assignment (tenant_id, role_id, user_id, created_by)
                    values (:t, :r, :u, :by) returning id""",
                                                      t=tenant_id, r=TENANT_ADMIN_ROLE, u=admin_id, by=actor.id)
                self._audit.record(actor.actor, "TENANT_CREATED", "tenant", tenant_id, {"name": name})
                self._audit.record(actor.actor, "MEMBER_ADDED", "user", admin_id, {"email": email})
                self._audit.record(actor.actor, "ROLE_ASSIGNED", "role_assignment", assignment_id,
                                   {"role": "Tenant Administrator", "userId": str(admin_id)})
                self._events.publish(TenantCreated(tenant_id))
                self._events.publish(MemberAdded(tenant_id, name, admin_id, actor.email))
                self._events.publish(RoleAssigned(tenant_id, assignment_id, "Tenant Administrator", None, [admin_id],
                                                  actor.email))
            return self._tenant(tenant_id)

    def set_tenant_status(self, tenant_id: UUID, status: str, version: int) -> TenantView:
        with self._db.tx():
            self._access.require_platform_admin()
            updated = self._db.execute("""
                update tenant set status = :s, updated_at = now(), version = version + 1
                 where id = :id and version = :v""", s=status, id=tenant_id, v=version)
            if not updated:
                exists = self._db.scalar("select exists (select 1 from tenant where id = :id)", id=tenant_id)
                raise stale_version("Tenant") if exists else not_found("Tenant")
            self._audit.record_platform(self._current_user.get().actor,
                                        "TENANT_ACTIVATED" if status == "ACTIVE" else "TENANT_SUSPENDED", "tenant",
                                        tenant_id)
            return self._tenant(tenant_id)

    def _tenant(self, tenant_id: UUID) -> TenantView:
        return TenantView(**self._db.one(_TENANT + " where t.id = :id", id=tenant_id))
