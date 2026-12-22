package com.studioautomation.platform.workforce;

import java.util.UUID;

/** The worker that sent the current request, authenticated by its credentials (ADR-0007). */
public record WorkerPrincipal(UUID id, UUID tenantId, String name, String pool) {

    /** Label used for audit records and history. */
    public String label() {
        return "worker:" + name;
    }
}
