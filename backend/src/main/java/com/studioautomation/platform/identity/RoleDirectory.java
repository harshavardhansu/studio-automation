package com.studioautomation.platform.identity;

import java.util.UUID;

/** Read-only lookups of roles visible to the current tenant (its own roles and the system roles). */
public interface RoleDirectory {

    boolean roleExists(UUID roleId);
}
