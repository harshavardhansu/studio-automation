package com.studioautomation.platform.notification;

import java.util.UUID;

import org.springframework.context.event.EventListener;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Component;
import org.springframework.transaction.annotation.Propagation;
import org.springframework.transaction.annotation.Transactional;

import com.studioautomation.platform.identity.MemberAddedEvent;
import com.studioautomation.platform.orchestration.ApprovalRequestedEvent;
import com.studioautomation.platform.orchestration.ExecutionFinishedEvent;
import com.studioautomation.platform.identity.RoleAssignedEvent;

/** Turns domain events into notifications, inside the transaction that produced the event. */
@Component
class NotificationProducer {

    private final JdbcClient jdbc;

    NotificationProducer(JdbcClient jdbc) {
        this.jdbc = jdbc;
    }

    @EventListener
    @Transactional(propagation = Propagation.MANDATORY)
    void on(MemberAddedEvent event) {
        insert(event.tenantId(), event.userId(), "ACCESS", "You were added to " + event.tenantName(),
                "Added by " + event.addedBy() + ".", "tenant", event.tenantId().toString());
    }

    @EventListener
    @Transactional(propagation = Propagation.MANDATORY)
    void on(RoleAssignedEvent event) {
        String scope = event.workspaceId() == null ? "for the whole tenant" : "for one workspace";
        for (UUID userId : event.affectedUserIds()) {
            insert(event.tenantId(), userId, "ACCESS", "You were given the " + event.roleName() + " role",
                    "Assigned " + scope + " by " + event.assignedBy() + ".", "role_assignment", event.assignmentId().toString());
        }
    }

    /** Failed, timed-out and stuck executions are reported to the member they ran as. Successes are not. */
    @EventListener
    @Transactional(propagation = Propagation.MANDATORY)
    void on(ExecutionFinishedEvent event) {
        if (event.notifyUserId() == null) {
            return;
        }
        String severity = switch (event.status()) {
            case FAILED, TIMED_OUT -> "WARNING";
            case NEEDS_REVIEW, UNKNOWN -> "CRITICAL";
            default -> null;
        };
        if (severity == null) {
            return;
        }
        String status = event.status().name().toLowerCase().replace('_', ' ');
        insert(event.tenantId(), event.notifyUserId(), "EXECUTION", severity,
                event.automationName() + " v" + event.versionNumber() + " " + status,
                event.errorMessage() == null ? "" : event.errorMessage(), "execution", event.executionId().toString());
    }

    @EventListener
    @Transactional(propagation = Propagation.MANDATORY)
    void on(ApprovalRequestedEvent event) {
        for (UUID userId : event.approverUserIds()) {
            insert(event.tenantId(), userId, "APPROVAL", "INFO", "Approval needed: " + event.title(),
                    event.automationName() + " is waiting for your decision.", "execution", event.executionId().toString());
        }
    }

    private void insert(UUID tenantId, UUID userId, String category, String title, String body, String resourceType,
                        String resourceId) {
        insert(tenantId, userId, category, "INFO", title, body, resourceType, resourceId);
    }

    private void insert(UUID tenantId, UUID userId, String category, String severity, String title, String body,
                        String resourceType, String resourceId) {
        jdbc.sql("""
                        insert into notification (tenant_id, recipient_user_id, category, severity, title, body,
                                                  resource_type, resource_id)
                        values (:t, :u, :c, :sev, :title, :body, :rt, :rid)""")
                .param("t", tenantId).param("u", userId).param("c", category).param("sev", severity)
                .param("title", title.length() > 300 ? title.substring(0, 300) : title).param("body", body)
                .param("rt", resourceType).param("rid", resourceId)
                .update();
    }
}
