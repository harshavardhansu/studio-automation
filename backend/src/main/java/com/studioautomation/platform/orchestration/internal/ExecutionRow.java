package com.studioautomation.platform.orchestration.internal;

import java.time.OffsetDateTime;
import java.util.UUID;

import com.studioautomation.platform.orchestration.ExecutionStatus;

/** One execution as stored. JSON columns are read as text. */
record ExecutionRow(UUID id, UUID tenantId, UUID workspaceId, UUID automationId, UUID automationVersionId,
                    int versionNumber, String definitionHash, UUID environmentId, ExecutionStatus status,
                    String triggerType, UUID triggerId, String triggerKey, UUID workItemId, UUID rerunOf, int chainDepth,
                    int priority, String inputs, String outputs, String error, String snapshot, boolean paused,
                    UUID runAsUserId, UUID createdBy, OffsetDateTime createdAt, OffsetDateTime queuedAt,
                    OffsetDateTime startedAt, OffsetDateTime endedAt, OffsetDateTime deadlineAt, OffsetDateTime updatedAt,
                    int replays, int engineAttempts, int nextStepSeq, long version) {

    static final String COLUMNS = """
            id, tenant_id, workspace_id, automation_id, automation_version_id, version_number, definition_hash,
            environment_id, status, trigger_type, trigger_id, trigger_key, work_item_id, rerun_of, chain_depth, priority,
            inputs::text as inputs, outputs::text as outputs, error::text as error, snapshot::text as snapshot, paused,
            run_as_user_id, created_by, created_at, queued_at, started_at, ended_at, deadline_at, updated_at, replays,
            engine_attempts, next_step_seq, version""";
}
