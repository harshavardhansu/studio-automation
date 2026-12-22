package com.studioautomation.platform.identity;

import java.util.Arrays;

/**
 * Permission catalog. Must match the {@code permission} table (seeded by migration).
 *
 * <p>Workspace-scoped permissions can be granted for the whole tenant or for a single workspace.
 * Tenant-scoped permissions are only effective when granted tenant-wide.
 */
public enum Permission {
    WORKSPACE_READ("workspace:read", true),
    WORKSPACE_MANAGE("workspace:manage", true),
    PROJECT_READ("project:read", true),
    PROJECT_MANAGE("project:manage", true),
    AUTOMATION_READ("automation:read", true),
    AUTOMATION_MANAGE("automation:manage", true),
    ENVIRONMENT_READ("environment:read", false),
    ENVIRONMENT_MANAGE("environment:manage", false),
    USER_READ("user:read", false),
    USER_MANAGE("user:manage", false),
    ROLE_READ("role:read", false),
    ROLE_MANAGE("role:manage", false),
    AUDIT_READ("audit:read", false),
    CONFIG_READ("config:read", false),
    CONFIG_MANAGE("config:manage", false),
    EXECUTION_READ("execution:read", true),
    EXECUTION_RUN("execution:run", true),
    EXECUTION_MANAGE("execution:manage", true),
    QUEUE_READ("queue:read", true),
    QUEUE_MANAGE("queue:manage", true),
    TRIGGER_MANAGE("trigger:manage", true),
    WORKER_READ("worker:read", false),
    WORKER_MANAGE("worker:manage", false),
    CREDENTIAL_READ("credential:read", false),
    CREDENTIAL_MANAGE("credential:manage", false);

    private final String code;
    private final boolean workspaceScoped;

    Permission(String code, boolean workspaceScoped) {
        this.code = code;
        this.workspaceScoped = workspaceScoped;
    }

    public String code() {
        return code;
    }

    public boolean workspaceScoped() {
        return workspaceScoped;
    }

    public static Permission fromCode(String code) {
        return Arrays.stream(values()).filter(p -> p.code.equals(code)).findFirst()
                .orElseThrow(() -> new IllegalArgumentException("Unknown permission: " + code));
    }
}
