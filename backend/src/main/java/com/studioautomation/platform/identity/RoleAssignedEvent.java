package com.studioautomation.platform.identity;

import java.util.List;
import java.util.UUID;

/**
 * A role was assigned. {@code affectedUserIds} are the users who gained it (the user, or every
 * current member of the group). Published inside the tenant's transaction.
 */
public record RoleAssignedEvent(UUID tenantId, UUID assignmentId, String roleName, UUID workspaceId,
                                List<UUID> affectedUserIds, String assignedBy) {
}
