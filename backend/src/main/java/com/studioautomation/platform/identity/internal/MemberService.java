package com.studioautomation.platform.identity.internal;

import java.time.OffsetDateTime;
import java.util.List;
import java.util.Map;
import java.util.UUID;

import org.springframework.context.ApplicationEventPublisher;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import com.studioautomation.platform.identity.AccessControl;
import com.studioautomation.platform.identity.CurrentUser;
import com.studioautomation.platform.identity.CurrentUserProvider;
import com.studioautomation.platform.identity.MemberAddedEvent;
import com.studioautomation.platform.identity.Permission;
import com.studioautomation.platform.shared.audit.AuditPublisher;
import com.studioautomation.platform.shared.tenant.TenantContext;
import com.studioautomation.platform.shared.web.ApiException;
import com.studioautomation.platform.shared.web.PageResponse;

/** Tenant membership: who may access the current tenant. */
@Service
public class MemberService {

    private final JdbcClient jdbc;
    private final AccessControl access;
    private final CurrentUserProvider currentUser;
    private final AuditPublisher audit;
    private final ApplicationEventPublisher events;
    private final AdminGuard adminGuard;

    MemberService(JdbcClient jdbc, AccessControl access, CurrentUserProvider currentUser, AuditPublisher audit,
                  ApplicationEventPublisher events, AdminGuard adminGuard) {
        this.jdbc = jdbc;
        this.access = access;
        this.currentUser = currentUser;
        this.audit = audit;
        this.events = events;
        this.adminGuard = adminGuard;
    }

    public record MemberView(UUID userId, String email, String displayName, String userStatus, String membershipStatus,
                             OffsetDateTime lastSignInAt, OffsetDateTime memberSince) {
    }

    private static final String SELECT_MEMBER = """
            select u.id as user_id, u.email, u.display_name, u.status as user_status, m.status as membership_status,
                   u.last_sign_in_at, m.created_at as member_since
              from tenant_membership m join app_user u on u.id = m.user_id
             where m.tenant_id = :tenantId""";

    @Transactional(readOnly = true)
    public PageResponse<MemberView> list(String query, int page, int size) {
        access.require(Permission.USER_READ);
        int safeSize = PageResponse.safeSize(size);
        int safePage = PageResponse.safePage(page);
        String pattern = query == null || query.isBlank() ? "%" : "%" + query.trim().toLowerCase() + "%";
        String filter = " and (u.email like :q or lower(u.display_name) like :q)";
        long total = jdbc.sql("select count(*) from (" + SELECT_MEMBER + filter + ") x")
                .param("tenantId", TenantContext.require()).param("q", pattern).query(Long.class).single();
        List<MemberView> items = jdbc.sql(SELECT_MEMBER + filter + " order by u.display_name limit :limit offset :offset")
                .param("tenantId", TenantContext.require()).param("q", pattern)
                .param("limit", safeSize).param("offset", (long) safePage * safeSize)
                .query(MemberView.class).list();
        return new PageResponse<>(items, safePage, safeSize, total);
    }

    @Transactional
    public MemberView add(String email, String displayName) {
        access.require(Permission.USER_MANAGE);
        CurrentUser actor = currentUser.get();
        UUID tenantId = TenantContext.require();
        UUID userId = UserProvisioning.ensureUser(jdbc, email, displayName);
        try {
            jdbc.sql("insert into tenant_membership (tenant_id, user_id, created_by) values (:t, :u, :by)")
                    .param("t", tenantId).param("u", userId).param("by", actor.id()).update();
        } catch (DuplicateKeyException e) {
            throw ApiException.conflict("This user is already a member of the tenant.");
        }
        MemberView member = get(userId);
        audit.record(actor.actor(), "MEMBER_ADDED", "user", userId, Map.of("email", member.email()));
        String tenantName = jdbc.sql("select name from tenant where id = :t").param("t", tenantId).query(String.class).single();
        events.publishEvent(new MemberAddedEvent(tenantId, tenantName, userId, actor.email()));
        return member;
    }

    @Transactional
    public MemberView setStatus(UUID userId, String status) {
        access.require(Permission.USER_MANAGE);
        CurrentUser actor = currentUser.get();
        get(userId);
        if ("DISABLED".equals(status)) {
            if (actor.id().equals(userId)) {
                throw ApiException.conflict("You cannot disable your own access.");
            }
            adminGuard.ensureAdministratorRemains(AdminGuard.Change.disablingUser(userId));
        }
        jdbc.sql("update tenant_membership set status = :s, updated_at = now() where tenant_id = :t and user_id = :u")
                .param("s", status).param("t", TenantContext.require()).param("u", userId).update();
        audit.record(actor.actor(), "DISABLED".equals(status) ? "MEMBER_DISABLED" : "MEMBER_ENABLED", "user", userId, Map.of());
        return get(userId);
    }

    @Transactional(readOnly = true)
    public MemberView get(UUID userId) {
        return jdbc.sql(SELECT_MEMBER + " and u.id = :userId")
                .param("tenantId", TenantContext.require()).param("userId", userId)
                .query(MemberView.class).optional()
                .orElseThrow(() -> ApiException.notFound("Member"));
    }
}
