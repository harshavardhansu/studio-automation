package com.studioautomation.platform.identity.internal;

import java.util.List;
import java.util.Optional;
import java.util.UUID;

import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import com.studioautomation.platform.identity.MemberDirectory;
import com.studioautomation.platform.identity.Permission;
import com.studioautomation.platform.shared.tenant.TenantContext;

/** Role and permission lookups for any member of the current tenant (row-level security applies). */
@Service
class MemberDirectoryService implements MemberDirectory {

    /** Role assignments of a user, directly or through groups, in the current tenant. */
    private static final String GRANTS = """
            select ra.role_id, ra.workspace_id
              from role_assignment ra
             where ra.tenant_id = :t
               and (ra.user_id = :u
                    or ra.group_id in (select gm.group_id from group_member gm where gm.tenant_id = :t and gm.user_id = :u))""";

    private final JdbcClient jdbc;

    MemberDirectoryService(JdbcClient jdbc) {
        this.jdbc = jdbc;
    }

    @Override
    @Transactional(readOnly = true)
    public Optional<String> activeMemberEmail(UUID userId) {
        return jdbc.sql("""
                        select u.email from tenant_membership m join app_user u on u.id = m.user_id
                         where m.tenant_id = :t and m.user_id = :u and m.status = 'ACTIVE' and u.status <> 'DISABLED'""")
                .param("t", TenantContext.require()).param("u", userId).query(String.class).optional();
    }

    @Override
    @Transactional(readOnly = true)
    public boolean has(UUID userId, Permission permission, UUID workspaceId) {
        if (activeMemberEmail(userId).isEmpty()) {
            return false;
        }
        return jdbc.sql("select exists (select 1 from (" + GRANTS + ") g join role_permission rp on rp.role_id = g.role_id"
                        + " where rp.permission_code = :p and (g.workspace_id is null or (:scoped and g.workspace_id = :w)))")
                .param("t", TenantContext.require()).param("u", userId).param("p", permission.code())
                .param("scoped", permission.workspaceScoped() && workspaceId != null).param("w", workspaceId)
                .query(Boolean.class).single();
    }

    @Override
    @Transactional(readOnly = true)
    public boolean holdsRole(UUID userId, UUID roleId, UUID workspaceId) {
        if (activeMemberEmail(userId).isEmpty()) {
            return false;
        }
        return roleGrants(userId).stream().anyMatch(g -> g.roleId().equals(roleId)
                && (g.workspaceId() == null || g.workspaceId().equals(workspaceId)));
    }

    @Override
    @Transactional(readOnly = true)
    public List<UUID> roleHolders(UUID roleId, UUID workspaceId) {
        return jdbc.sql("""
                        select distinct m.user_id
                          from tenant_membership m
                          join app_user u on u.id = m.user_id
                          join role_assignment ra on ra.tenant_id = m.tenant_id
                               and (ra.user_id = m.user_id
                                    or ra.group_id in (select gm.group_id from group_member gm
                                                        where gm.tenant_id = m.tenant_id and gm.user_id = m.user_id))
                         where m.tenant_id = :t and m.status = 'ACTIVE' and u.status <> 'DISABLED'
                           and ra.role_id = :r and (ra.workspace_id is null or ra.workspace_id = :w)""")
                .param("t", TenantContext.require()).param("r", roleId).param("w", workspaceId)
                .query(UUID.class).list();
    }

    @Override
    @Transactional(readOnly = true)
    public List<RoleGrant> roleGrants(UUID userId) {
        return jdbc.sql(GRANTS).param("t", TenantContext.require()).param("u", userId)
                .query((rs, n) -> new RoleGrant(rs.getObject("role_id", UUID.class), rs.getObject("workspace_id", UUID.class)))
                .list();
    }
}
