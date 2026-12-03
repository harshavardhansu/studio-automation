package com.studioautomation.platform.identity;

import java.util.UUID;

/**
 * Authorization decisions for the current user within the current tenant.
 *
 * <p>The {@code require*} methods record an ACCESS_DENIED audit event and throw a 403 API error
 * when the permission is missing.
 */
public interface AccessControl {

    /** Requires the permission tenant-wide. */
    void require(Permission permission);

    /** Requires the permission tenant-wide or for the given workspace. */
    void require(Permission permission, UUID workspaceId);

    boolean has(Permission permission);

    boolean has(Permission permission, UUID workspaceId);

    /** The workspaces in which the current user holds a workspace-scoped permission. */
    WorkspaceScope scope(Permission permission);

    void requirePlatformAdmin();
}
