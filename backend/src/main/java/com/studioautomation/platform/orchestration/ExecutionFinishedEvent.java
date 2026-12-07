package com.studioautomation.platform.orchestration;

import java.util.UUID;

/**
 * An execution reached a terminal status. Published inside the transaction that recorded it.
 *
 * @param notifyUserId the member who started the execution or owns its trigger, if any
 */
public record ExecutionFinishedEvent(UUID tenantId, UUID executionId, UUID automationId, String automationName,
                                     int versionNumber, ExecutionStatus status, String errorMessage, UUID notifyUserId) {
}
