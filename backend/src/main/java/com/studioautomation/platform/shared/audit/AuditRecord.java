package com.studioautomation.platform.shared.audit;

import java.util.Map;
import java.util.UUID;

/**
 * An auditable fact, published as an application event by any module and persisted by the audit
 * module in the publisher's transaction (so a change and its audit entry commit or fail together).
 *
 * @param tenantId     tenant the event belongs to, or null for platform-level events
 * @param actorUserId  acting user, or null for the system
 * @param actorLabel   human-readable actor (email or "system")
 * @param action       verb in UPPER_SNAKE_CASE, e.g. WORKSPACE_CREATED
 * @param resourceType resource kind, e.g. workspace
 * @param resourceId   resource identifier, if any
 * @param outcome      SUCCESS, DENIED or FAILURE
 * @param details      small, non-secret context values
 */
public record AuditRecord(
        UUID tenantId,
        UUID actorUserId,
        String actorLabel,
        String action,
        String resourceType,
        String resourceId,
        Outcome outcome,
        Map<String, Object> details,
        String clientIp) {

    public enum Outcome {
        SUCCESS, DENIED, FAILURE
    }

    public AuditRecord {
        details = details == null ? Map.of() : Map.copyOf(details);
    }
}
