package com.studioautomation.platform.orchestration;

import java.util.List;
import java.util.UUID;

/** A Human approval is waiting for a decision. Published inside the transaction that registered it. */
public record ApprovalRequestedEvent(UUID tenantId, UUID approvalId, UUID executionId, String automationName,
                                     String title, List<UUID> approverUserIds) {
}
