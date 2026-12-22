package com.studioautomation.platform.workflow;

import java.util.Map;
import java.util.Optional;

/**
 * Durable side of an execution, supplied by the orchestration engine (ADR-0006). The interpreter
 * asks the host for everything that is not deterministic; the host answers from the execution's
 * stored history, so replaying a definition with the same history always reaches the same state.
 *
 * <p>Debug runs have no host: delays are skipped and human approvals stop the run.
 */
public interface ExecutionHost {

    enum WaitKind {
        /** Fires after {@code delaySeconds}. Resolution: {@code {}}. */
        TIMER,
        /**
         * Resolved by a person. {@code delaySeconds} is the timeout (0: none). Resolution:
         * {@code {decision: APPROVED|REJECTED|TIMED_OUT, comment, decidedBy}}.
         */
        APPROVAL,
        /**
         * A deadline that does not suspend the path: {@link #await} returns its resolution once it
         * has fired and is empty until then. Released when no longer needed.
         */
        DEADLINE,
        /**
         * Performed by a registered worker (ADR-0007). {@code details} carries the capability, pool and
         * task. Resolution: {@code {status: SUCCEEDED|FAILED|UNKNOWN, outputs, error, workerName}}.
         */
        WORKER
    }

    /**
     * @param key          structural, replay-stable key (see {@link WorkflowInterpreter.Step#key()})
     * @param nodeId       the activity that waits
     * @param delaySeconds timer delay, approval timeout or deadline, in seconds
     * @param details      non-secret context shown to operators (approval title, role and so on)
     */
    record WaitRequest(String key, WaitKind kind, String nodeId, String label, long delaySeconds,
                       Map<String, Object> details) {
        public WaitRequest {
            details = details == null ? Map.of() : Map.copyOf(details);
        }
    }

    /**
     * The stored resolution of a wait, or empty while it is pending. The first request for a key
     * registers the wait. For {@link WaitKind#TIMER} and {@link WaitKind#APPROVAL} an empty result
     * suspends the current path; for {@link WaitKind#DEADLINE} it does not.
     */
    Optional<Map<String, Object>> await(WaitRequest request);

    /** The wait (normally a deadline) is no longer needed; a pending one is cancelled. */
    void release(String key);
}
