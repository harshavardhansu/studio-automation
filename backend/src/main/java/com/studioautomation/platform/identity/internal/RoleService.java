package com.studioautomation.platform.identity.internal;

import java.sql.Array;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.time.OffsetDateTime;
import java.util.Arrays;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;

import org.springframework.context.ApplicationEventPublisher;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import com.studioautomation.platform.identity.AccessControl;
import com.studioautomation.platform.identity.CurrentUser;
import com.studioautomation.platform.identity.CurrentUserProvider;
import com.studioautomation.platform.identity.Permission;
import com.studioautomation.platform.identity.RoleAssignedEvent;
import com.studioautomation.platform.shared.audit.AuditPublisher;
import com.studioautomation.platform.shared.tenant.TenantContext;
import com.studioautomation.platform.shared.web.ApiException;

/** Roles, the permission catalog and role assignments in the current tenant. */
@Service
public class RoleService {

    private final JdbcClient jdbc;
    private final AccessControl access;
    private final CurrentUserProvider currentUser;
    private final AuditPublisher audit;
    private final ApplicationEventPublisher events;
    private final AdminGuard adminGuard;

    RoleService(JdbcClient jdbc, AccessControl access, CurrentUserProvider currentUser, AuditPublisher audit,
                ApplicationEventPublisher events, AdminGuard adminGuard) {
        this.jdbc = jdbc;
        this.access = access;
        this.currentUser = currentUser;
        this.audit = audit;
        this.events = events;
        this.adminGuard = adminGuard;
    }

    public record PermissionView(String code, String description, boolean workspaceScoped) {
    }

    public record RoleView(UUID id, String name, String description, boolean system, List<String> permissions, long version) {
    }

    public record AssignmentView(UUID id, UUID roleId, String roleName, UUID userId, String userEmail, UUID groupId,
                                 String groupName, UUID workspaceId, OffsetDateTime createdAt) {
    }

    @Transactional(readOnly = true)
    public List<PermissionView> permissionCatalog() {
        access.require(Permission.ROLE_READ);
        return jdbc.sql("select code, description from permission order by code")
                .query((rs, n) -> new PermissionView(rs.getString(1), rs.getString(2),
                        Permission.fromCode(rs.getString(1)).workspaceScoped()))
                .list();
    }

    private static final String SELECT_ROLE = """
            select r.id, r.name, r.description, r.tenant_id is null as system, r.version,
                   coalesce(array_agg(rp.permission_code order by rp.permission_code)
                            filter (where rp.permission_code is not null), '{}') as permissions
              from role r left join role_permission rp on rp.role_id = r.id""";

    @Transactional(readOnly = true)
    public List<RoleView> roles() {
        access.require(Permission.ROLE_READ);
        return jdbc.sql(SELECT_ROLE + " group by r.id order by r.tenant_id is not null, r.name")
                .query(RoleService::mapRole).list();
    }

    @Transactional
    public RoleView createRole(String name, String description, List<String> permissions) {
        access.require(Permission.ROLE_MANAGE);
        Set<String> codes = validate(permissions);
        UUID id;
        try {
            id = jdbc.sql("insert into role (tenant_id, name, description) values (:t, :n, :d) returning id")
                    .param("t", TenantContext.require()).param("n", name.trim()).param("d", description == null ? "" : description.trim())
                    .query(UUID.class).single();
        } catch (DuplicateKeyException e) {
            throw ApiException.conflict("A role with this name already exists.");
        }
        insertPermissions(id, codes);
        audit.record(currentUser.get().actor(), "ROLE_CREATED", "role", id, Map.of("name", name.trim(), "permissions", List.copyOf(codes)));
        return role(id);
    }

    @Transactional
    public RoleView updateRole(UUID roleId, String name, String description, List<String> permissions, long version) {
        access.require(Permission.ROLE_MANAGE);
        RoleView existing = role(roleId);
        if (existing.system()) {
            throw ApiException.forbidden("Built-in roles cannot be changed.");
        }
        Set<String> codes = validate(permissions);
        int updated;
        try {
            updated = jdbc.sql("""
                            update role set name = :n, description = :d, updated_at = now(), version = version + 1
                             where id = :id and version = :v""")
                    .param("n", name.trim()).param("d", description == null ? "" : description.trim())
                    .param("id", roleId).param("v", version).update();
        } catch (DuplicateKeyException e) {
            throw ApiException.conflict("A role with this name already exists.");
        }
        if (updated == 0) {
            throw ApiException.staleVersion("Role");
        }
        jdbc.sql("delete from role_permission where role_id = :id").param("id", roleId).update();
        insertPermissions(roleId, codes);
        audit.record(currentUser.get().actor(), "ROLE_UPDATED", "role", roleId,
                Map.of("name", name.trim(), "permissions", List.copyOf(codes), "previousPermissions", existing.permissions()));
        return role(roleId);
    }

    @Transactional
    public void deleteRole(UUID roleId) {
        access.require(Permission.ROLE_MANAGE);
        RoleView existing = role(roleId);
        if (existing.system()) {
            throw ApiException.forbidden("Built-in roles cannot be deleted.");
        }
        boolean assigned = jdbc.sql("select exists (select 1 from role_assignment where role_id = :id)").param("id", roleId)
                .query(Boolean.class).single();
        if (assigned) {
            throw ApiException.conflict("Remove this role's assignments before deleting it.");
        }
        jdbc.sql("delete from role where id = :id").param("id", roleId).update();
        audit.record(currentUser.get().actor(), "ROLE_DELETED", "role", roleId, Map.of("name", existing.name()));
    }

    private static final String SELECT_ASSIGNMENT = """
            select ra.id, ra.role_id, r.name as role_name, ra.user_id, u.email as user_email, ra.group_id,
                   g.name as group_name, ra.workspace_id, ra.created_at
              from role_assignment ra
              join role r on r.id = ra.role_id
              left join app_user u on u.id = ra.user_id
              left join user_group g on g.id = ra.group_id
             where ra.tenant_id = :t""";

    @Transactional(readOnly = true)
    public List<AssignmentView> assignments() {
        access.require(Permission.ROLE_READ);
        return jdbc.sql(SELECT_ASSIGNMENT + " order by r.name, u.email, g.name")
                .param("t", TenantContext.require()).query(AssignmentView.class).list();
    }

    @Transactional
    public AssignmentView assign(UUID roleId, UUID userId, UUID groupId, UUID workspaceId) {
        access.require(Permission.ROLE_MANAGE);
        if ((userId == null) == (groupId == null)) {
            throw ApiException.badRequest("Assign a role to exactly one user or one group.");
        }
        // A workspace-scoped assignment grants only the role's workspace-level permissions; its
        // tenant-level permissions (e.g. user:manage) take effect only when assigned tenant-wide.
        RoleView role = role(roleId);
        UUID tenantId = TenantContext.require();
        CurrentUser actor = currentUser.get();
        UUID id;
        try {
            id = jdbc.sql("""
                            insert into role_assignment (tenant_id, role_id, user_id, group_id, workspace_id, created_by)
                            values (:t, :r, :u, :g, :w, :by) returning id""")
                    .param("t", tenantId).param("r", roleId).param("u", userId).param("g", groupId)
                    .param("w", workspaceId).param("by", actor.id())
                    .query(UUID.class).single();
        } catch (DuplicateKeyException e) {
            throw ApiException.conflict("This role is already assigned with the same scope.");
        }
        AssignmentView view = assignment(id);
        Map<String, Object> details = new java.util.HashMap<>();
        details.put("role", role.name());
        if (userId != null) {
            details.put("userId", userId.toString());
        }
        if (groupId != null) {
            details.put("groupId", groupId.toString());
        }
        if (workspaceId != null) {
            details.put("workspaceId", workspaceId.toString());
        }
        audit.record(actor.actor(), "ROLE_ASSIGNED", "role_assignment", id, details);

        List<UUID> affected = userId != null ? List.of(userId)
                : jdbc.sql("select user_id from group_member where group_id = :g").param("g", groupId).query(UUID.class).list();
        events.publishEvent(new RoleAssignedEvent(tenantId, id, role.name(), workspaceId, affected, actor.email()));
        return view;
    }

    @Transactional
    public void unassign(UUID assignmentId) {
        access.require(Permission.ROLE_MANAGE);
        AssignmentView existing = assignment(assignmentId);
        adminGuard.ensureAdministratorRemains(AdminGuard.Change.removingAssignment(assignmentId));
        jdbc.sql("delete from role_assignment where id = :id").param("id", assignmentId).update();
        audit.record(currentUser.get().actor(), "ROLE_UNASSIGNED", "role_assignment", assignmentId,
                Map.of("role", existing.roleName()));
    }

    private AssignmentView assignment(UUID id) {
        return jdbc.sql(SELECT_ASSIGNMENT + " and ra.id = :id")
                .param("t", TenantContext.require()).param("id", id)
                .query(AssignmentView.class).optional()
                .orElseThrow(() -> ApiException.notFound("Role assignment"));
    }

    private RoleView role(UUID id) {
        return jdbc.sql(SELECT_ROLE + " where r.id = :id group by r.id").param("id", id)
                .query(RoleService::mapRole).optional()
                .orElseThrow(() -> ApiException.notFound("Role"));
    }

    private void insertPermissions(UUID roleId, Set<String> codes) {
        for (String code : codes) {
            jdbc.sql("insert into role_permission (role_id, permission_code) values (:r, :c)")
                    .param("r", roleId).param("c", code).update();
        }
    }

    private static Set<String> validate(List<String> permissions) {
        Set<String> codes = new LinkedHashSet<>();
        for (String code : permissions == null ? List.<String>of() : permissions) {
            try {
                codes.add(Permission.fromCode(code).code());
            } catch (IllegalArgumentException e) {
                throw ApiException.badRequest("Unknown permission: " + code);
            }
        }
        if (codes.isEmpty()) {
            throw ApiException.badRequest("A role needs at least one permission.");
        }
        return codes;
    }

    private static RoleView mapRole(ResultSet rs, int n) throws SQLException {
        Array array = rs.getArray("permissions");
        List<String> permissions = Arrays.asList((String[]) array.getArray());
        return new RoleView(rs.getObject("id", UUID.class), rs.getString("name"), rs.getString("description"),
                rs.getBoolean("system"), permissions, rs.getLong("version"));
    }
}
