package com.studioautomation.platform.controlcenter;

import java.util.Collection;
import java.util.Map;
import java.util.Optional;
import java.util.UUID;

/**
 * Read access to automations and their published versions for other modules (the orchestration
 * engine). Lookups are limited to the current tenant by row-level security and do not check the
 * current user's permissions; callers authorize first.
 */
public interface AutomationDirectory {

    Optional<AutomationRef> automation(UUID automationId);

    /** A version with a workflow definition, in any status (PUBLISHED or RETIRED). */
    Optional<WorkflowVersion> version(UUID automationId, int versionNumber);

    Optional<WorkflowVersion> versionById(UUID versionId);

    Optional<String> environmentStatus(UUID environmentId);

    /** The highest PUBLISHED version number of the automation, if any. */
    Optional<Integer> latestPublishedVersion(UUID automationId);

    /** Automation names by id (missing ids are left out). */
    Map<UUID, String> automationNames(Collection<UUID> automationIds);

    /** Environment names by id (missing ids are left out). */
    Map<UUID, String> environmentNames(Collection<UUID> environmentIds);

    /** @param status ACTIVE or ARCHIVED */
    record AutomationRef(UUID id, UUID workspaceId, UUID projectId, String name, String status) {
    }

    /** @param status PUBLISHED or RETIRED */
    record WorkflowVersion(UUID id, UUID automationId, String automationName, UUID workspaceId, int versionNumber,
                           String status, String definitionHash, String definition) {
    }
}
