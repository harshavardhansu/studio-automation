/**
 * Canonical workflow definition shared by the Studio and the execution engine: the versioned
 * definition model, activity catalog, expression language (CEL), validation, an in-memory
 * interpreter used for debug runs, and version comparison.
 *
 * <p>This module has no database access and no web layer. It is open so that the Control Center
 * (Studio APIs) and the future orchestration engine use exactly the same classes.
 */
@ApplicationModule(displayName = "Workflow Definition", type = ApplicationModule.Type.OPEN)
package com.studioautomation.platform.workflow;

import org.springframework.modulith.ApplicationModule;
