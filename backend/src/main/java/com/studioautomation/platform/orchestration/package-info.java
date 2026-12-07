/**
 * Orchestration engine (ADR-0006): durable executions of published workflow versions, their
 * lifecycle and history, durable waits (timers, human approvals, deadlines), work queues and work
 * items, schedules and completion triggers, and the engine that advances all of them.
 *
 * <p>Public API for other modules: {@link com.studioautomation.platform.orchestration.ExecutionStatus}
 * and the published events.
 */
@ApplicationModule(displayName = "Orchestration")
package com.studioautomation.platform.orchestration;

import org.springframework.modulith.ApplicationModule;
