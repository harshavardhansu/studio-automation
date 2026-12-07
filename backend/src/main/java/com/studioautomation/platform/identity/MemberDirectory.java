package com.studioautomation.platform.identity;

import java.util.List;
import java.util.Optional;
import java.util.UUID;

/**
 * Authorization facts about any member of the current tenant, not only the current user. Used
 * where work happens on someone's behalf without a request from them: scheduled runs check their
 * owner's rights at every fire, and approvals are offered to the members of a role.
 */
public interface MemberDirectory {

    /** The member's email if they are an active member of the current tenant and an active user. */
    Optional<String> activeMemberEmail(UUID userId);

    /** Whether the member holds the permission tenant-wide or (if workspace-scoped) for the workspace. */
    boolean has(UUID userId, Permission permission, UUID workspaceId);

    /** Whether the member holds the role tenant-wide or for the workspace, directly or through a group. */
    boolean holdsRole(UUID userId, UUID roleId, UUID workspaceId);

    /** Active members who hold the role tenant-wide or for the workspace. */
    List<UUID> roleHolders(UUID roleId, UUID workspaceId);

    /** The roles the member holds: role id and workspace (null: tenant-wide). */
    List<RoleGrant> roleGrants(UUID userId);

    record RoleGrant(UUID roleId, UUID workspaceId) {
    }
}
