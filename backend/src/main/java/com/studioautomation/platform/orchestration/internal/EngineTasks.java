package com.studioautomation.platform.orchestration.internal;

import java.time.OffsetDateTime;
import java.util.List;
import java.util.UUID;

import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Component;
import org.springframework.transaction.annotation.Propagation;
import org.springframework.transaction.annotation.Transactional;

/**
 * The durable task queue (ADR-0006, {@code engine_task}). One row per (kind, subject): requesting a
 * task that already exists moves its due time instead of adding a duplicate.
 *
 * <p>Tasks for an execution are only changed by transactions that hold the execution's row lock,
 * so a decision that asks for an advance can never be overwritten by a concurrent advance.
 */
@Component
class EngineTasks {

    enum Kind { ADVANCE, TIMEOUT, FIRE_TRIGGER, DISPATCH_QUEUE, WORKER_LEASE }

    record Task(UUID id, Kind kind, UUID tenantId, UUID subjectId, OffsetDateTime dueAt, int attempts) {
    }

    private final JdbcClient jdbc;

    EngineTasks(JdbcClient jdbc) {
        this.jdbc = jdbc;
    }

    /** Ensures the task is due no later than {@code due} (an earlier existing due time is kept). */
    @Transactional(propagation = Propagation.MANDATORY)
    void requestBy(Kind kind, UUID tenantId, UUID subjectId, OffsetDateTime due, int priority) {
        jdbc.sql("""
                        insert into engine_task (kind, tenant_id, subject_id, due_at, priority, updated_at)
                        values (:k, :t, :s, :d, :p, :d)
                        on conflict (kind, subject_id) do update
                           set due_at = least(engine_task.due_at, excluded.due_at), priority = excluded.priority,
                               updated_at = excluded.updated_at""")
                .param("k", kind.name()).param("t", tenantId).param("s", subjectId).param("d", due).param("p", priority)
                .update();
    }

    /** Sets the task's due time exactly (used by the transaction that owns the subject's lock). */
    @Transactional(propagation = Propagation.MANDATORY)
    void schedule(Kind kind, UUID tenantId, UUID subjectId, OffsetDateTime due, int priority) {
        jdbc.sql("""
                        insert into engine_task (kind, tenant_id, subject_id, due_at, priority, updated_at)
                        values (:k, :t, :s, :d, :p, now())
                        on conflict (kind, subject_id) do update
                           set due_at = excluded.due_at, priority = excluded.priority, updated_at = now()""")
                .param("k", kind.name()).param("t", tenantId).param("s", subjectId).param("d", due).param("p", priority)
                .update();
    }

    @Transactional(propagation = Propagation.MANDATORY)
    void cancel(Kind kind, UUID subjectId) {
        jdbc.sql("delete from engine_task where kind = :k and subject_id = :s")
                .param("k", kind.name()).param("s", subjectId).update();
    }

    /** Claims due tasks that no live node holds, highest priority first, and leases them to {@code node}. */
    @Transactional
    List<Task> claim(UUID node, OffsetDateTime now, OffsetDateTime leaseUntil, int limit) {
        return jdbc.sql("""
                        with due as (
                            select id from engine_task
                             where due_at <= :now and (lease_until is null or lease_until < :now)
                             order by priority desc, due_at
                             limit :n
                             for update skip locked)
                        update engine_task t set lease_owner = :node, lease_until = :until, updated_at = :now
                          from due where t.id = due.id
                        returning t.id, t.kind, t.tenant_id, t.subject_id, t.due_at, t.attempts""")
                .param("now", now).param("n", limit).param("node", node).param("until", leaseUntil)
                .query((rs, i) -> new Task(rs.getObject("id", UUID.class), Kind.valueOf(rs.getString("kind")),
                        rs.getObject("tenant_id", UUID.class), rs.getObject("subject_id", UUID.class),
                        rs.getObject("due_at", OffsetDateTime.class), rs.getInt("attempts")))
                .list();
    }

    /** Gives a processed task back (if it still exists and is still ours); its due time is what processing set. */
    @Transactional
    void release(UUID taskId, UUID node) {
        jdbc.sql("""
                        update engine_task set lease_owner = null, lease_until = null, attempts = 0, last_error = null,
                               updated_at = now()
                         where id = :id and lease_owner = :node""")
                .param("id", taskId).param("node", node).update();
    }

    /** Removes a task outright (its subject is gone or finished). */
    @Transactional
    void drop(UUID taskId) {
        jdbc.sql("delete from engine_task where id = :id").param("id", taskId).update();
    }

    /** Records a failed attempt and retries the task at {@code retryAt}. */
    @Transactional
    void failed(UUID taskId, UUID node, String error, OffsetDateTime retryAt) {
        jdbc.sql("""
                        update engine_task set lease_owner = null, lease_until = null, attempts = attempts + 1,
                               last_error = :e, due_at = greatest(due_at, :retry), updated_at = now()
                         where id = :id and lease_owner = :node""")
                .param("id", taskId).param("node", node).param("e", error).param("retry", retryAt).update();
    }

    /** Releases the leases of nodes that stopped sending heartbeats, so other nodes take over at once. */
    @Transactional
    int releaseLeasesOfDeadNodes(OffsetDateTime heartbeatBefore) {
        return jdbc.sql("""
                        update engine_task set lease_owner = null, lease_until = null, updated_at = now()
                         where lease_owner in (select id from engine_node
                                                where heartbeat_at < :before or stopped_at is not null)""")
                .param("before", heartbeatBefore).update();
    }
}
