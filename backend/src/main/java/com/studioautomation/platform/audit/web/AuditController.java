package com.studioautomation.platform.audit.web;

import java.time.Instant;
import java.util.Map;
import java.util.UUID;

import jakarta.validation.constraints.Pattern;
import org.springframework.format.annotation.DateTimeFormat;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import com.studioautomation.platform.audit.internal.AuditLog;
import com.studioautomation.platform.audit.internal.AuditLog.StoredEvent;
import com.studioautomation.platform.audit.internal.AuditLog.Verification;
import com.studioautomation.platform.identity.AccessControl;
import com.studioautomation.platform.identity.Permission;
import com.studioautomation.platform.shared.web.PageResponse;

/** Audit history search and chain verification, for a tenant and for the platform. */
@RestController
@RequestMapping("/api/v1")
class AuditController {

    private final AuditLog auditLog;
    private final AccessControl access;

    AuditController(AuditLog auditLog, AccessControl access) {
        this.auditLog = auditLog;
        this.access = access;
    }

    record AuditEventView(UUID id, long sequence, Instant occurredAt, UUID actorUserId, String actorLabel, String action,
                          String resourceType, String resourceId, String outcome, Map<String, Object> details,
                          String clientIp, String hash) {
        static AuditEventView of(StoredEvent e) {
            return new AuditEventView(e.id(), e.seq(), e.occurredAt(), e.actorUserId(), e.actorLabel(), e.action(),
                    e.resourceType(), e.resourceId(), e.outcome(), e.detailsAsMap(), e.clientIp(), e.hash());
        }
    }

    @GetMapping("/tenants/{tenantId}/audit-events")
    PageResponse<AuditEventView> tenantEvents(@PathVariable UUID tenantId,
                                              @RequestParam(required = false) String action,
                                              @RequestParam(required = false) String resourceType,
                                              @RequestParam(required = false) String resourceId,
                                              @RequestParam(required = false) UUID actorUserId,
                                              @RequestParam(required = false) @Pattern(regexp = "SUCCESS|DENIED|FAILURE") String outcome,
                                              @RequestParam(required = false) @DateTimeFormat(iso = DateTimeFormat.ISO.DATE_TIME) Instant from,
                                              @RequestParam(required = false) @DateTimeFormat(iso = DateTimeFormat.ISO.DATE_TIME) Instant to,
                                              @RequestParam(defaultValue = "0") int page,
                                              @RequestParam(defaultValue = "50") int size) {
        access.require(Permission.AUDIT_READ);
        return search(new AuditLog.Filter(blankToNull(action), blankToNull(resourceType), blankToNull(resourceId),
                actorUserId, outcome, from, to), page, size);
    }

    @GetMapping("/tenants/{tenantId}/audit-events/verification")
    Verification verifyTenant(@PathVariable UUID tenantId) {
        access.require(Permission.AUDIT_READ);
        return auditLog.verifyCurrentChain();
    }

    @GetMapping("/platform/audit-events")
    PageResponse<AuditEventView> platformEvents(@RequestParam(required = false) String action,
                                                @RequestParam(defaultValue = "0") int page,
                                                @RequestParam(defaultValue = "50") int size) {
        access.requirePlatformAdmin();
        return search(new AuditLog.Filter(blankToNull(action), null, null, null, null, null, null), page, size);
    }

    @GetMapping("/platform/audit-events/verification")
    Verification verifyPlatform() {
        access.requirePlatformAdmin();
        return auditLog.verifyCurrentChain();
    }

    private PageResponse<AuditEventView> search(AuditLog.Filter filter, int page, int size) {
        int safeSize = PageResponse.safeSize(size);
        int safePage = PageResponse.safePage(page);
        AuditLog.Page result = auditLog.search(filter, safePage, safeSize);
        return new PageResponse<>(result.items().stream().map(AuditEventView::of).toList(), safePage, safeSize, result.total());
    }

    private static String blankToNull(String value) {
        return value == null || value.isBlank() ? null : value.trim();
    }
}
