package com.studioautomation.platform.notification;

import java.util.UUID;

import org.springframework.context.event.EventListener;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Component;
import org.springframework.transaction.annotation.Propagation;
import org.springframework.transaction.annotation.Transactional;

import com.studioautomation.platform.identity.MemberAddedEvent;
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

    private void insert(UUID tenantId, UUID userId, String category, String title, String body, String resourceType,
                        String resourceId) {
        jdbc.sql("""
                        insert into notification (tenant_id, recipient_user_id, category, title, body, resource_type, resource_id)
                        values (:t, :u, :c, :title, :body, :rt, :rid)""")
                .param("t", tenantId).param("u", userId).param("c", category).param("title", title).param("body", body)
                .param("rt", resourceType).param("rid", resourceId)
                .update();
    }
}
