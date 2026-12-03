package com.studioautomation.platform.identity.internal;

import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.Set;
import java.util.UUID;

import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Service;
import org.springframework.web.context.request.RequestAttributes;
import org.springframework.web.context.request.RequestContextHolder;

import com.studioautomation.platform.identity.AccessControl;
import com.studioautomation.platform.identity.CurrentUser;
import com.studioautomation.platform.identity.CurrentUserProvider;
import com.studioautomation.platform.identity.Permission;
import com.studioautomation.platform.identity.WorkspaceScope;
import com.studioautomation.platform.shared.audit.AuditPublisher;
import com.studioautomation.platform.shared.audit.AuditRecord;
import com.studioautomation.platform.shared.tenant.TenantContext;
import com.studioautomation.platform.shared.web.ApiException;

/**
 * Role-based access control. A user's effective permissions are the union of the roles assigned
 * to them directly and to their groups; an assignment applies tenant-wide or to one workspace.
 * Computed once per request.
 */
@Service
class AccessControlService implements AccessControl {

    private static final String CACHE_ATTRIBUTE = AccessControlService.class.getName();

    private final JdbcClient jdbc;
    private final CurrentUserProvider currentUser;
    private final AuditPublisher audit;

    AccessControlService(JdbcClient jdbc, CurrentUserProvider currentUser, AuditPublisher audit) {
        this.jdbc = jdbc;
        this.currentUser = currentUser;
        this.audit = audit;
    }

    @Override
    public void require(Permission permission) {
        if (!has(permission)) {
            deny(permission, null);
        }
    }

    @Override
    public void require(Permission permission, UUID workspaceId) {
        if (!has(permission, workspaceId)) {
            deny(permission, workspaceId);
        }
    }

    @Override
    public boolean has(Permission permission) {
        return effective().tenantWide().contains(permission.code());
    }

    @Override
    public boolean has(Permission permission, UUID workspaceId) {
        EffectivePermissions effective = effective();
        if (effective.tenantWide().contains(permission.code())) {
            return true;
        }
        return permission.workspaceScoped()
                && effective.byWorkspace().getOrDefault(workspaceId, Set.of()).contains(permission.code());
    }

    @Override
    public WorkspaceScope scope(Permission permission) {
        EffectivePermissions effective = effective();
        if (effective.tenantWide().contains(permission.code())) {
            return new WorkspaceScope(true, Set.of());
        }
        Set<UUID> ids = new HashSet<>();
        if (permission.workspaceScoped()) {
            effective.byWorkspace().forEach((workspaceId, codes) -> {
                if (codes.contains(permission.code())) {
                    ids.add(workspaceId);
                }
            });
        }
        return new WorkspaceScope(false, ids);
    }

    @Override
    public void requirePlatformAdmin() {
        CurrentUser user = currentUser.get();
        if (!user.platformAdmin()) {
            audit.recordIndependently(null, user.actor(), "ACCESS_DENIED", "platform", null, AuditRecord.Outcome.DENIED,
                    Map.of("permission", "platform:admin"));
            throw ApiException.forbidden("Platform administrator rights are required.");
        }
    }

    /** The current user's effective permissions in the current tenant. */
    EffectivePermissions effective() {
        UUID tenantId = TenantContext.require();
        RequestAttributes request = RequestContextHolder.getRequestAttributes();
        String key = CACHE_ATTRIBUTE + ":" + tenantId;
        if (request != null && request.getAttribute(key, RequestAttributes.SCOPE_REQUEST) instanceof EffectivePermissions cached) {
            return cached;
        }
        EffectivePermissions computed = load(tenantId, currentUser.get().id());
        if (request != null) {
            request.setAttribute(key, computed, RequestAttributes.SCOPE_REQUEST);
        }
        return computed;
    }

    private EffectivePermissions load(UUID tenantId, UUID userId) {
        Set<String> tenantWide = new HashSet<>();
        Map<UUID, Set<String>> byWorkspace = new LinkedHashMap<>();
        jdbc.sql("""
                        select ra.workspace_id, rp.permission_code
                          from role_assignment ra
                          join role_permission rp on rp.role_id = ra.role_id
                         where ra.tenant_id = :tenantId
                           and (ra.user_id = :userId
                                or ra.group_id in (select gm.group_id from group_member gm
                                                    where gm.tenant_id = :tenantId and gm.user_id = :userId))""")
                .param("tenantId", tenantId).param("userId", userId)
                .query(rs -> {
                    UUID workspaceId = rs.getObject("workspace_id", UUID.class);
                    String code = rs.getString("permission_code");
                    if (workspaceId == null) {
                        tenantWide.add(code);
                    } else {
                        byWorkspace.computeIfAbsent(workspaceId, k -> new HashSet<>()).add(code);
                    }
                });
        return new EffectivePermissions(Set.copyOf(tenantWide), Map.copyOf(new HashMap<>(byWorkspace)));
    }

    private void deny(Permission permission, UUID workspaceId) {
        UUID tenantId = TenantContext.require();
        Map<String, Object> details = new HashMap<>();
        details.put("permission", permission.code());
        if (workspaceId != null) {
            details.put("workspaceId", workspaceId.toString());
        }
        audit.recordIndependently(tenantId, currentUser.get().actor(), "ACCESS_DENIED", "permission", permission.code(),
                AuditRecord.Outcome.DENIED, details);
        throw ApiException.forbidden("You do not have the '" + permission.code() + "' permission"
                + (workspaceId == null ? "." : " for this workspace."));
    }

    record EffectivePermissions(Set<String> tenantWide, Map<UUID, Set<String>> byWorkspace) {
    }
}
