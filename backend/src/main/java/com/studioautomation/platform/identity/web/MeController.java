package com.studioautomation.platform.identity.web;

import java.time.OffsetDateTime;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;

import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import com.studioautomation.platform.identity.CurrentUser;
import com.studioautomation.platform.identity.CurrentUserProvider;
import com.studioautomation.platform.identity.internal.EffectiveAccess;

/** The signed-in user's profile, tenants and effective permissions. */
@RestController
@RequestMapping("/api/v1")
class MeController {

    private final CurrentUserProvider currentUser;
    private final JdbcClient jdbc;
    private final EffectiveAccess effectiveAccess;

    MeController(CurrentUserProvider currentUser, JdbcClient jdbc, EffectiveAccess effectiveAccess) {
        this.currentUser = currentUser;
        this.jdbc = jdbc;
        this.effectiveAccess = effectiveAccess;
    }

    record TenantSummary(UUID id, String name, String slug, String status, String organizationName) {
    }

    record MeResponse(UUID id, String email, String displayName, boolean platformAdmin, OffsetDateTime lastSignInAt,
                      List<TenantSummary> tenants) {
    }

    record AccessResponse(UUID tenantId, Set<String> tenantWide, Map<UUID, Set<String>> workspaces) {
    }

    @GetMapping("/me")
    @Transactional(readOnly = true)
    MeResponse me() {
        CurrentUser user = currentUser.get();
        List<TenantSummary> tenants = jdbc.sql("""
                        select t.id, t.name, t.slug, t.status, o.name as organization_name
                          from tenant_membership m
                          join tenant t on t.id = m.tenant_id
                          join organization o on o.id = t.organization_id
                         where m.user_id = :u and m.status = 'ACTIVE'
                         order by t.name""")
                .param("u", user.id()).query(TenantSummary.class).list();
        OffsetDateTime lastSignIn = jdbc.sql("select last_sign_in_at from app_user where id = :u")
                .param("u", user.id()).query(OffsetDateTime.class).optional().orElse(null);
        return new MeResponse(user.id(), user.email(), user.displayName(), user.platformAdmin(), lastSignIn, tenants);
    }

    @GetMapping("/tenants/{tenantId}/me/access")
    AccessResponse access(@PathVariable UUID tenantId) {
        var effective = effectiveAccess.current();
        return new AccessResponse(tenantId, effective.tenantWide(), effective.byWorkspace());
    }
}
