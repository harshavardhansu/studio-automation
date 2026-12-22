package com.studioautomation.platform.secrets;

import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Optional;
import java.util.UUID;

/**
 * Credentials for other modules (ADR-0008). All methods work in the current tenant.
 */
public interface CredentialDirectory {

    /** What an execution needs to refer to a credential. Contains no secret. */
    record CredentialBinding(UUID id, String name, String type, String headerName, List<String> allowedHosts) {
        public CredentialBinding {
            allowedHosts = List.copyOf(allowedHosts);
        }
    }

    /** A credential with its value, for one use by a worker. Never stored, logged or cached. */
    record CredentialMaterial(UUID id, String name, String type, String headerName, List<String> allowedHosts,
                              Map<String, String> values) {
        public CredentialMaterial {
            allowedHosts = List.copyOf(allowedHosts);
            values = Map.copyOf(values);
        }

        @Override
        public String toString() {
            return "CredentialMaterial[" + name + ", " + type + ", values hidden]";
        }
    }

    /**
     * The credential with this name for an environment: one bound to the environment first, then
     * the tenant-wide one.
     */
    Optional<CredentialBinding> resolve(String name, UUID environmentId);

    /**
     * The credential's current value, read from the secret store. The use is audited with the
     * given actor label and context (for example the execution and worker task).
     */
    CredentialMaterial reveal(UUID credentialId, String actorLabel, Map<String, Object> context);

    /** Whether a credential restricted to {@code allowedHosts} may be sent to {@code host}. */
    static boolean hostAllowed(List<String> allowedHosts, String host) {
        if (host == null || host.isBlank()) {
            return false;
        }
        String h = host.toLowerCase(Locale.ROOT);
        if (h.startsWith("[") && h.endsWith("]")) {
            h = h.substring(1, h.length() - 1);
        }
        for (String allowed : allowedHosts) {
            String a = allowed.toLowerCase(Locale.ROOT);
            if (a.startsWith("*.") ? h.endsWith(a.substring(1)) && h.length() > a.length() - 1 : h.equals(a)) {
                return true;
            }
        }
        return false;
    }
}
