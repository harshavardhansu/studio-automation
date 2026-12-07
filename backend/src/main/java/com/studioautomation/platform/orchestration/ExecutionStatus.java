package com.studioautomation.platform.orchestration;

import java.util.EnumSet;
import java.util.Map;
import java.util.Set;

/**
 * The execution lifecycle. Every change of status must be allowed by {@link #canMoveTo} and is
 * stored as an execution transition with an audit record.
 *
 * <p>COMPENSATING and UNKNOWN are part of the model but not entered in Phase 3: they need
 * activities with external side effects (workers, connectors), which Phase 3 does not have.
 */
public enum ExecutionStatus {
    CREATED, VALIDATING, QUEUED, DISPATCHED, RUNNING, WAITING_FOR_APPROVAL, RETRYING, COMPENSATING,
    SUCCEEDED, FAILED, CANCELLED, TIMED_OUT, UNKNOWN, NEEDS_REVIEW;

    private static final Set<ExecutionStatus> TERMINAL = EnumSet.of(SUCCEEDED, FAILED, CANCELLED, TIMED_OUT, UNKNOWN,
            NEEDS_REVIEW);

    /** Statuses in which a running execution can be cancelled, time out or need review. */
    private static final Set<ExecutionStatus> ACTIVE = EnumSet.of(QUEUED, DISPATCHED, RUNNING, WAITING_FOR_APPROVAL,
            RETRYING, COMPENSATING);

    private static final Map<ExecutionStatus, Set<ExecutionStatus>> NEXT = Map.ofEntries(
            Map.entry(CREATED, EnumSet.of(VALIDATING, CANCELLED)),
            Map.entry(VALIDATING, EnumSet.of(QUEUED, FAILED, CANCELLED)),
            Map.entry(QUEUED, EnumSet.of(DISPATCHED, CANCELLED, TIMED_OUT, NEEDS_REVIEW)),
            Map.entry(DISPATCHED, EnumSet.of(RUNNING, RETRYING, CANCELLED, TIMED_OUT, NEEDS_REVIEW, UNKNOWN)),
            Map.entry(RUNNING, EnumSet.of(WAITING_FOR_APPROVAL, RETRYING, COMPENSATING, SUCCEEDED, FAILED, CANCELLED,
                    TIMED_OUT, NEEDS_REVIEW, UNKNOWN)),
            Map.entry(WAITING_FOR_APPROVAL, EnumSet.of(RUNNING, RETRYING, SUCCEEDED, FAILED, CANCELLED, TIMED_OUT,
                    NEEDS_REVIEW)),
            Map.entry(RETRYING, EnumSet.of(RUNNING, WAITING_FOR_APPROVAL, SUCCEEDED, FAILED, CANCELLED, TIMED_OUT,
                    NEEDS_REVIEW)),
            Map.entry(COMPENSATING, EnumSet.of(FAILED, CANCELLED, NEEDS_REVIEW, UNKNOWN)),
            Map.entry(SUCCEEDED, EnumSet.noneOf(ExecutionStatus.class)),
            Map.entry(FAILED, EnumSet.noneOf(ExecutionStatus.class)),
            Map.entry(CANCELLED, EnumSet.noneOf(ExecutionStatus.class)),
            Map.entry(TIMED_OUT, EnumSet.noneOf(ExecutionStatus.class)),
            Map.entry(UNKNOWN, EnumSet.of(NEEDS_REVIEW)),
            Map.entry(NEEDS_REVIEW, EnumSet.noneOf(ExecutionStatus.class)));

    public boolean terminal() {
        return TERMINAL.contains(this);
    }

    public boolean active() {
        return ACTIVE.contains(this);
    }

    public boolean canMoveTo(ExecutionStatus next) {
        return NEXT.get(this).contains(next);
    }

    public Set<ExecutionStatus> allowedNext() {
        return Set.copyOf(NEXT.get(this));
    }
}
