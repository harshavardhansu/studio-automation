"""Role and permission lookups for any member of the current tenant (row-level security applies)."""

from uuid import UUID

from studio.identity.api import Permission, RoleGrant
from studio.shared.context import TenantContext
from studio.shared.db import Database

_GRANTS = """
    select ra.role_id, ra.workspace_id
      from role_assignment ra
     where ra.tenant_id = :t
       and (ra.user_id = :u
            or ra.group_id in (select gm.group_id from group_member gm where gm.tenant_id = :t and gm.user_id = :u))"""


_HOLDERS = """
    select distinct m.user_id
      from tenant_membership m
      join app_user u on u.id = m.user_id
      join role_assignment ra on ra.tenant_id = m.tenant_id
           and (ra.user_id = m.user_id
                or ra.group_id in (select gm.group_id from group_member gm
                                    where gm.tenant_id = m.tenant_id and gm.user_id = m.user_id))
     where m.tenant_id = :t and m.status = 'ACTIVE' and u.status <> 'DISABLED'"""


class DirectoryService:
    """Implements ``MemberDirectory`` and ``RoleDirectory``."""

    def __init__(self, db: Database) -> None:
        self._db = db

    def tenant_suspended(self) -> bool:
        status: str = self._db.scalar("select status from tenant where id = :t", t=TenantContext.require())
        return status != "ACTIVE"

    def active_member_email(self, user_id: UUID) -> str | None:
        email: str | None = self._db.scalar("""
            select u.email from tenant_membership m join app_user u on u.id = m.user_id
             where m.tenant_id = :t and m.user_id = :u and m.status = 'ACTIVE' and u.status <> 'DISABLED'""",
                                            t=TenantContext.require(), u=user_id)
        return email

    def has(self, user_id: UUID, permission: Permission, workspace_id: UUID | None) -> bool:
        if self.active_member_email(user_id) is None:
            return False
        return bool(self._db.scalar(
            f"""select exists (select 1 from ({_GRANTS}) g join role_permission rp on rp.role_id = g.role_id
                 where rp.permission_code = :p
                   and (g.workspace_id is null or (:scoped and g.workspace_id = cast(:w as uuid))))""",
            t=TenantContext.require(), u=user_id, p=permission.code,
            scoped=permission.workspace_scoped and workspace_id is not None, w=workspace_id))

    def holds_role(self, user_id: UUID, role_id: UUID, workspace_id: UUID | None) -> bool:
        return self.active_member_email(user_id) is not None and any(
            g.role_id == role_id and g.workspace_id in (None, workspace_id) for g in self.role_grants(user_id))

    def role_holders(self, role_id: UUID, workspace_id: UUID | None) -> list[UUID]:
        return self._db.scalars(_HOLDERS + """
               and ra.role_id = :r and (ra.workspace_id is null or ra.workspace_id = cast(:w as uuid))""",
                                t=TenantContext.require(), r=role_id, w=workspace_id)

    def holders(self, permission: Permission, workspace_id: UUID | None) -> list[UUID]:
        return self._db.scalars(_HOLDERS + """
               and (ra.workspace_id is null or (:scoped and ra.workspace_id = cast(:w as uuid)))
               and exists (select 1 from role_permission rp
                            where rp.role_id = ra.role_id and rp.permission_code = :p)""",
                                t=TenantContext.require(), p=permission.code, w=workspace_id,
                                scoped=permission.workspace_scoped)

    def role_grants(self, user_id: UUID) -> list[RoleGrant]:
        return [RoleGrant(r["role_id"], r["workspace_id"])
                for r in self._db.all(_GRANTS, t=TenantContext.require(), u=user_id)]

    def role_exists(self, role_id: UUID) -> bool:
        return bool(self._db.scalar("select exists (select 1 from role where id = :id)", id=role_id))

    def role_names(self) -> dict[str, UUID]:
        return {r["name"]: r["id"] for r in self._db.all("select name, id from role order by tenant_id nulls first")}
