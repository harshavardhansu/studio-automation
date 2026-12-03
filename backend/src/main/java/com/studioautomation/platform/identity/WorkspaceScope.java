package com.studioautomation.platform.identity;

import java.util.Set;
import java.util.UUID;

/** The workspaces in which the current user holds a permission: all of them, or a specific set. */
public record WorkspaceScope(boolean allWorkspaces, Set<UUID> workspaceIds) {

    public WorkspaceScope {
        workspaceIds = Set.copyOf(workspaceIds);
    }

    public boolean includes(UUID workspaceId) {
        return allWorkspaces || workspaceIds.contains(workspaceId);
    }

    public boolean isEmpty() {
        return !allWorkspaces && workspaceIds.isEmpty();
    }
}
