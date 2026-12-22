package com.studioautomation.platform.workforce;

import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.UUID;

/**
 * Worker state for the orchestration engine. All methods run in the worker's tenant context.
 */
public interface WorkerRegistry {

    /** What a worker reports about itself at registration and with every heartbeat. */
    record AgentReport(List<String> capabilities, String agentVersion, String os, String hostName, String sessionType,
                       Integer slots) {
    }

    /** A worker as the engine sees it. {@code available}: active, online, not in maintenance or quarantine. */
    record WorkerState(UUID id, String name, String pool, List<String> capabilities, boolean interactiveSession,
                       int slots, boolean available) {
    }

    /** The worker that sent the current request. Throws 401 outside an authenticated worker request. */
    WorkerPrincipal current();

    /** Records a heartbeat and the worker's report; returns its state afterwards. */
    WorkerState heartbeat(WorkerPrincipal worker, AgentReport report);

    Optional<WorkerState> state(UUID workerId);

    /**
     * Records the outcome of a task. Consecutive infrastructure failures quarantine the worker
     * automatically; any other outcome resets the count.
     */
    void taskFinished(UUID workerId, UUID taskId, String outcome, boolean infrastructureFailure, String message);

    /** Appends to the worker's history. */
    void event(UUID workerId, String event, String message, Map<String, Object> details, String actorLabel);
}
