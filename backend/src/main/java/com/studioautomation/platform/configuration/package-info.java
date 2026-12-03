/**
 * Configuration: non-secret, tenant-wide or environment-specific configuration entries.
 * Secrets are never stored here; they will be referenced from a secret store.
 */
@ApplicationModule(displayName = "Configuration")
package com.studioautomation.platform.configuration;

import org.springframework.modulith.ApplicationModule;
