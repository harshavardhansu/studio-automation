package com.studioautomation.platform.identity;

import java.util.UUID;

/** A user was given access to a tenant. Published inside the tenant's transaction. */
public record MemberAddedEvent(UUID tenantId, String tenantName, UUID userId, String addedBy) {
}
