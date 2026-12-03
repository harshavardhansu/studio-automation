package com.studioautomation.platform.identity.internal;

import java.util.Map;
import java.util.Optional;
import java.util.UUID;

import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Component;
import org.springframework.web.servlet.HandlerInterceptor;
import org.springframework.web.servlet.HandlerMapping;

import com.studioautomation.platform.identity.CurrentUser;
import com.studioautomation.platform.identity.CurrentUserProvider;
import com.studioautomation.platform.shared.audit.AuditPublisher;
import com.studioautomation.platform.shared.audit.AuditRecord;
import com.studioautomation.platform.shared.tenant.TenantContext;
import com.studioautomation.platform.shared.web.ApiException;

/**
 * Gatekeeper for every {@code /api/v1/tenants/{tenantId}/**} request.
 *
 * <p>Establishes the {@link TenantContext} only after verifying that the tenant exists and is
 * active and that the caller is an active member. Non-members get 404 so tenant identifiers
 * cannot be probed. Platform administrators get no implicit tenant access.
 */
@Component
class TenantAccessInterceptor implements HandlerInterceptor {

    private final CurrentUserProvider currentUser;
    private final JdbcClient jdbc;
    private final AuditPublisher audit;

    TenantAccessInterceptor(CurrentUserProvider currentUser, JdbcClient jdbc, AuditPublisher audit) {
        this.currentUser = currentUser;
        this.jdbc = jdbc;
        this.audit = audit;
    }

    @Override
    public boolean preHandle(HttpServletRequest request, HttpServletResponse response, Object handler) {
        TenantContext.clear();
        @SuppressWarnings("unchecked")
        Map<String, String> vars = (Map<String, String>) request.getAttribute(HandlerMapping.URI_TEMPLATE_VARIABLES_ATTRIBUTE);
        if (vars == null || vars.get("tenantId") == null) {
            return true;
        }
        UUID tenantId = parse(vars.get("tenantId")).orElseThrow(() -> ApiException.notFound("Tenant"));
        CurrentUser user = currentUser.get();

        record Access(String tenantStatus, String memberStatus) {
        }
        Optional<Access> access = jdbc.sql("""
                        select t.status as tenant_status, m.status as member_status
                          from tenant t
                          left join tenant_membership m on m.tenant_id = t.id and m.user_id = :userId
                         where t.id = :tenantId""")
                .param("userId", user.id()).param("tenantId", tenantId)
                .query(Access.class).optional();

        if (access.isEmpty() || access.get().memberStatus() == null) {
            audit.recordIndependently(null, user.actor(), "TENANT_ACCESS_DENIED", "tenant", tenantId,
                    AuditRecord.Outcome.DENIED, Map.of("reason", "not a member"));
            throw ApiException.notFound("Tenant");
        }
        if (!"ACTIVE".equals(access.get().tenantStatus())) {
            throw ApiException.forbidden("This tenant is suspended.");
        }
        if (!"ACTIVE".equals(access.get().memberStatus())) {
            audit.recordIndependently(tenantId, user.actor(), "TENANT_ACCESS_DENIED", "tenant", tenantId,
                    AuditRecord.Outcome.DENIED, Map.of("reason", "membership disabled"));
            throw ApiException.forbidden("Your access to this tenant is disabled.");
        }
        TenantContext.set(tenantId);
        return true;
    }

    @Override
    public void afterCompletion(HttpServletRequest request, HttpServletResponse response, Object handler, Exception ex) {
        TenantContext.clear();
    }

    private static Optional<UUID> parse(String value) {
        try {
            return Optional.of(UUID.fromString(value));
        } catch (IllegalArgumentException e) {
            return Optional.empty();
        }
    }
}
