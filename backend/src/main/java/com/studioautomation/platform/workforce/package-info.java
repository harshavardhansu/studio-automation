/**
 * Digital workforce (ADR-0007): workers, their registration and credentials, health, pools,
 * maintenance, quarantine and history, and authentication of worker requests.
 *
 * <p>Public API for other modules: {@link com.studioautomation.platform.workforce.WorkerRegistry}
 * and {@link com.studioautomation.platform.workforce.WorkerPrincipal}.
 */
@ApplicationModule(displayName = "Workforce")
package com.studioautomation.platform.workforce;

import org.springframework.modulith.ApplicationModule;
