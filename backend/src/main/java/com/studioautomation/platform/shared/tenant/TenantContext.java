package com.studioautomation.platform.shared.tenant;

import java.util.Optional;
import java.util.UUID;
import java.util.function.Supplier;

/**
 * The tenant the current thread is acting for.
 *
 * <p>Every database connection handed to application code is stamped with this tenant
 * ({@code app.tenant_id}), and PostgreSQL row-level security only exposes that tenant's rows.
 * With no tenant set, tenant tables appear empty. The context must be established only after the
 * caller's membership in the tenant has been verified.
 */
public final class TenantContext {

    private static final ThreadLocal<UUID> CURRENT = new ThreadLocal<>();

    private TenantContext() {
    }

    public static Optional<UUID> current() {
        return Optional.ofNullable(CURRENT.get());
    }

    public static UUID require() {
        UUID tenantId = CURRENT.get();
        if (tenantId == null) {
            throw new IllegalStateException("No tenant context is established for this operation");
        }
        return tenantId;
    }

    /** Sets the tenant for the rest of the current request. Must be paired with {@link #clear()}. */
    public static void set(UUID tenantId) {
        CURRENT.set(tenantId);
    }

    public static void clear() {
        CURRENT.remove();
    }

    /** Runs an action as the given tenant (null = platform scope), restoring the previous context afterwards. */
    public static <T> T callAs(UUID tenantId, Supplier<T> action) {
        UUID previous = CURRENT.get();
        if (tenantId == null) {
            CURRENT.remove();
        } else {
            CURRENT.set(tenantId);
        }
        try {
            return action.get();
        } finally {
            if (previous == null) {
                CURRENT.remove();
            } else {
                CURRENT.set(previous);
            }
        }
    }

    public static void runAs(UUID tenantId, Runnable action) {
        callAs(tenantId, () -> {
            action.run();
            return null;
        });
    }
}
