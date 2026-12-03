package com.studioautomation.platform.identity.internal;

import java.util.Map;
import java.util.Set;
import java.util.UUID;

import org.springframework.stereotype.Component;

/** Read access to the current user's effective permissions in the current tenant (for UI gating). */
@Component
public class EffectiveAccess {

    private final AccessControlService accessControl;

    EffectiveAccess(AccessControlService accessControl) {
        this.accessControl = accessControl;
    }

    public Snapshot current() {
        var effective = accessControl.effective();
        return new Snapshot(effective.tenantWide(), effective.byWorkspace());
    }

    public record Snapshot(Set<String> tenantWide, Map<UUID, Set<String>> byWorkspace) {
    }
}
