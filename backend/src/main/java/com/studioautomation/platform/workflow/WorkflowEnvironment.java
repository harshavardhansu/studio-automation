package com.studioautomation.platform.workflow;

import java.util.Optional;
import java.util.UUID;

/**
 * What validation and debug runs need to know about the tenant, supplied by the caller. Keeps
 * this module free of database access.
 */
public interface WorkflowEnvironment {

    /** A published (not retired) version of another automation, if it exists and the caller may read it. */
    Optional<SubWorkflow> subWorkflow(UUID automationId, int versionNumber);

    boolean configurationKeyExists(String key);

    /** The configuration value for a key in an environment (falling back to the default), as a plain value. */
    Optional<Object> configurationValue(String key, UUID environmentId);

    boolean roleExists(UUID roleId);

    record SubWorkflow(UUID automationId, String automationName, int versionNumber, WorkflowDefinition definition) {
    }

    /** An environment with nothing in it; useful for tests and offline validation. */
    WorkflowEnvironment EMPTY = new WorkflowEnvironment() {
        @Override
        public Optional<SubWorkflow> subWorkflow(UUID automationId, int versionNumber) {
            return Optional.empty();
        }

        @Override
        public boolean configurationKeyExists(String key) {
            return false;
        }

        @Override
        public Optional<Object> configurationValue(String key, UUID environmentId) {
            return Optional.empty();
        }

        @Override
        public boolean roleExists(UUID roleId) {
            return false;
        }
    };
}
