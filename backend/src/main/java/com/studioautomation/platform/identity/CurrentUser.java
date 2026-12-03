package com.studioautomation.platform.identity;

import java.util.UUID;

import com.studioautomation.platform.shared.audit.AuditPublisher;

/** The authenticated, provisioned platform user making the current request. */
public record CurrentUser(UUID id, String email, String displayName, boolean platformAdmin) {

    public AuditPublisher.Actor actor() {
        return new AuditPublisher.Actor(id, email);
    }
}
