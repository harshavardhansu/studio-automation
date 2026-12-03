package com.studioautomation.platform.shared.audit;

import java.util.Map;
import java.util.UUID;

import org.springframework.context.ApplicationEventPublisher;
import org.springframework.stereotype.Component;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.TransactionDefinition;
import org.springframework.transaction.support.TransactionTemplate;

import com.studioautomation.platform.shared.tenant.TenantContext;
import com.studioautomation.platform.shared.web.RequestInfo;

/**
 * Publishes {@link AuditRecord}s.
 *
 * <p>{@link #record} joins the caller's transaction, so the audit entry exists only if the change
 * commits. {@link #recordIndependently} commits on its own, for events that must survive a
 * rolled-back request, such as access denials.
 */
@Component
public class AuditPublisher {

    private final ApplicationEventPublisher events;
    private final TransactionTemplate independentTransaction;

    AuditPublisher(ApplicationEventPublisher events, PlatformTransactionManager transactionManager) {
        this.events = events;
        this.independentTransaction = new TransactionTemplate(transactionManager);
        this.independentTransaction.setPropagationBehavior(TransactionDefinition.PROPAGATION_REQUIRES_NEW);
    }

    public void record(Actor actor, String action, String resourceType, Object resourceId, Map<String, Object> details) {
        events.publishEvent(build(TenantContext.current().orElse(null), actor, action, resourceType, resourceId,
                AuditRecord.Outcome.SUCCESS, details));
    }

    /** Records an event in its own committed transaction for the given tenant (null = platform). */
    public void recordIndependently(UUID tenantId, Actor actor, String action, String resourceType, Object resourceId,
                                    AuditRecord.Outcome outcome, Map<String, Object> details) {
        AuditRecord record = build(tenantId, actor, action, resourceType, resourceId, outcome, details);
        TenantContext.runAs(tenantId, () -> independentTransaction.executeWithoutResult(s -> events.publishEvent(record)));
    }

    /** Records a platform-level event inside the caller's transaction (no tenant context). */
    public void recordPlatform(Actor actor, String action, String resourceType, Object resourceId, Map<String, Object> details) {
        events.publishEvent(build(null, actor, action, resourceType, resourceId, AuditRecord.Outcome.SUCCESS, details));
    }

    private static AuditRecord build(UUID tenantId, Actor actor, String action, String resourceType, Object resourceId,
                                     AuditRecord.Outcome outcome, Map<String, Object> details) {
        return new AuditRecord(tenantId, actor.userId(), actor.label(), action, resourceType,
                resourceId == null ? null : resourceId.toString(), outcome, details, RequestInfo.clientIp());
    }

    /** Who performed an audited action. */
    public record Actor(UUID userId, String label) {
        public static final Actor SYSTEM = new Actor(null, "system");
    }
}
