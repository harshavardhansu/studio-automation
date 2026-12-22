package com.studioautomation.platform.secrets.internal;

import java.util.Map;

/**
 * Where credential values live (ADR-0008). Paths are relative to the platform's own area of the
 * store, for example {@code tenants/<tenantId>/credentials/<credentialId>}.
 */
interface SecretStore {

    /** False when no secret store is configured: nothing can be written or read. */
    boolean configured();

    /** Stores a new version of the values; returns its version number. */
    int write(String path, Map<String, String> values);

    /** The values of a version. */
    Map<String, String> read(String path, int version);

    /** Deletes every version and the metadata. */
    void delete(String path);
}
