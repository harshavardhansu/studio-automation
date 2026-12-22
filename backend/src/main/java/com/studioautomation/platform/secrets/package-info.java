/**
 * Secrets (ADR-0008): credentials whose values live only in HashiCorp Vault. This module stores
 * their metadata, writes and rotates values, and hands a value out only for a running worker task
 * that refers to it.
 *
 * <p>Public API for other modules: {@link com.studioautomation.platform.secrets.CredentialDirectory}.
 */
@ApplicationModule(displayName = "Secrets")
package com.studioautomation.platform.secrets;

import org.springframework.modulith.ApplicationModule;
