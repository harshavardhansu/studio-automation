/**
 * Audit: persists {@link com.studioautomation.platform.shared.audit.AuditRecord} events in an
 * append-only, hash-chained log and lets authorized users search and verify it.
 */
@ApplicationModule(displayName = "Audit")
package com.studioautomation.platform.audit;

import org.springframework.modulith.ApplicationModule;
