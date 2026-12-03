package com.studioautomation.platform.notification;

import java.time.OffsetDateTime;
import java.util.List;
import java.util.UUID;

import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;

import com.studioautomation.platform.identity.CurrentUserProvider;
import com.studioautomation.platform.shared.tenant.TenantContext;
import com.studioautomation.platform.shared.web.ApiException;
import com.studioautomation.platform.shared.web.PageResponse;

/** The current user's notifications in a tenant. Users only ever see their own notifications. */
@RestController
@RequestMapping("/api/v1/tenants/{tenantId}/notifications")
class NotificationController {

    private final JdbcClient jdbc;
    private final CurrentUserProvider currentUser;

    NotificationController(JdbcClient jdbc, CurrentUserProvider currentUser) {
        this.jdbc = jdbc;
        this.currentUser = currentUser;
    }

    record NotificationView(UUID id, String category, String severity, String title, String body, String resourceType,
                            String resourceId, OffsetDateTime createdAt, OffsetDateTime readAt) {
    }

    record UnreadCount(long unread) {
    }

    @GetMapping
    @Transactional(readOnly = true)
    PageResponse<NotificationView> list(@PathVariable UUID tenantId, @RequestParam(defaultValue = "false") boolean unreadOnly,
                                        @RequestParam(defaultValue = "0") int page, @RequestParam(defaultValue = "25") int size) {
        int safeSize = PageResponse.safeSize(size);
        int safePage = PageResponse.safePage(page);
        String filter = " where tenant_id = :t and recipient_user_id = :u" + (unreadOnly ? " and read_at is null" : "");
        long total = jdbc.sql("select count(*) from notification" + filter)
                .param("t", TenantContext.require()).param("u", currentUser.get().id()).query(Long.class).single();
        List<NotificationView> items = jdbc.sql("""
                        select id, category, severity, title, body, resource_type, resource_id, created_at, read_at
                          from notification""" + filter + " order by created_at desc limit :limit offset :offset")
                .param("t", TenantContext.require()).param("u", currentUser.get().id())
                .param("limit", safeSize).param("offset", (long) safePage * safeSize)
                .query(NotificationView.class).list();
        return new PageResponse<>(items, safePage, safeSize, total);
    }

    @GetMapping("/unread-count")
    @Transactional(readOnly = true)
    UnreadCount unreadCount(@PathVariable UUID tenantId) {
        return new UnreadCount(jdbc.sql("""
                        select count(*) from notification where tenant_id = :t and recipient_user_id = :u and read_at is null""")
                .param("t", TenantContext.require()).param("u", currentUser.get().id()).query(Long.class).single());
    }

    @PostMapping("/{notificationId}/read")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    @Transactional
    void markRead(@PathVariable UUID tenantId, @PathVariable UUID notificationId) {
        int updated = jdbc.sql("""
                        update notification set read_at = coalesce(read_at, now())
                         where id = :id and tenant_id = :t and recipient_user_id = :u""")
                .param("id", notificationId).param("t", TenantContext.require()).param("u", currentUser.get().id()).update();
        if (updated == 0) {
            throw ApiException.notFound("Notification");
        }
    }

    @PostMapping("/read-all")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    @Transactional
    void markAllRead(@PathVariable UUID tenantId) {
        jdbc.sql("update notification set read_at = now() where tenant_id = :t and recipient_user_id = :u and read_at is null")
                .param("t", TenantContext.require()).param("u", currentUser.get().id()).update();
    }
}
