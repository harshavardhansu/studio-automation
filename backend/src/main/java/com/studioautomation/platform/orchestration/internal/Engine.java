package com.studioautomation.platform.orchestration.internal;

import java.net.InetAddress;
import java.time.Duration;
import java.time.OffsetDateTime;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.context.SmartLifecycle;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Component;

import com.studioautomation.platform.orchestration.internal.EngineTasks.Task;
import com.studioautomation.platform.shared.tenant.TenantContext;

/**
 * The engine node (ADR-0006): claims due tasks from {@code engine_task} with leases, processes
 * each inside its tenant's context, and records heartbeats so other nodes can take over the
 * leases of a node that died. Any number of nodes may run against the same database.
 *
 * <p>Processing is at-least-once: a task whose node dies is processed again by another node after
 * the lease is released. Every handler is safe to repeat, because it works under the subject's
 * row lock and decides from stored state.
 */
@Component
public class Engine implements SmartLifecycle {

    private static final Logger log = LoggerFactory.getLogger(Engine.class);
    private static final Duration MAX_RETRY_DELAY = Duration.ofMinutes(5);

    private final UUID nodeId = UUID.randomUUID();
    private final JdbcClient jdbc;
    private final EngineTasks tasks;
    private final Advancer advancer;
    private final QueueService queues;
    private final TriggerService triggers;
    private final WorkerTasks workerTasks;
    private final ExecutionLifecycle lifecycle;
    private final EngineProperties properties;
    private volatile boolean running;
    private volatile boolean registered;
    private Thread loop;
    private OffsetDateTime lastHeartbeat;

    Engine(JdbcClient jdbc, EngineTasks tasks, Advancer advancer, QueueService queues, TriggerService triggers,
           WorkerTasks workerTasks,
           ExecutionLifecycle lifecycle, EngineProperties properties) {
        this.jdbc = jdbc;
        this.tasks = tasks;
        this.advancer = advancer;
        this.queues = queues;
        this.triggers = triggers;
        this.workerTasks = workerTasks;
        this.lifecycle = lifecycle;
        this.properties = properties;
    }

    public UUID nodeId() {
        return nodeId;
    }

    @Override
    public void start() {
        if (!properties.enabled()) {
            log.info("Orchestration engine loop is disabled (studio.engine.enabled=false)");
            return;
        }
        register();
        running = true;
        loop = Thread.ofVirtual().name("engine-" + nodeId).start(this::run);
        log.info("Orchestration engine node {} started", nodeId);
    }

    @Override
    public void stop() {
        running = false;
        if (loop != null) {
            loop.interrupt();
            try {
                loop.join(Duration.ofSeconds(30));
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
            }
        }
        if (registered) {
            jdbc.sql("update engine_node set stopped_at = now() where id = :id").param("id", nodeId).update();
            jdbc.sql("update engine_task set lease_owner = null, lease_until = null where lease_owner = :id")
                    .param("id", nodeId).update();
        }
    }

    @Override
    public boolean isRunning() {
        return running;
    }

    private void register() {
        if (registered) {
            return;
        }
        String host;
        try {
            host = InetAddress.getLocalHost().getHostName();
        } catch (Exception e) {
            host = "unknown";
        }
        OffsetDateTime now = lifecycle.now();
        jdbc.sql("insert into engine_node (id, host, started_at, heartbeat_at) values (:id, :h, :now, :now)")
                .param("id", nodeId).param("h", host).param("now", now).update();
        lastHeartbeat = now;
        registered = true;
    }

    private void run() {
        while (running) {
            try {
                heartbeat(false);
                if (processBatch() == 0) {
                    Thread.sleep(properties.pollInterval());
                }
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
                return;
            } catch (Exception e) {
                log.error("Engine loop error; continuing", e);
                try {
                    Thread.sleep(properties.pollInterval().multipliedBy(4));
                } catch (InterruptedException ie) {
                    return;
                }
            }
        }
    }

    private void heartbeat(boolean force) {
        OffsetDateTime now = lifecycle.now();
        if (!force && lastHeartbeat != null && now.isBefore(lastHeartbeat.plus(properties.heartbeatInterval()))) {
            return;
        }
        jdbc.sql("update engine_node set heartbeat_at = :now where id = :id").param("now", now).param("id", nodeId)
                .update();
        lastHeartbeat = now;
        int released = tasks.releaseLeasesOfDeadNodes(now.minus(properties.nodeTimeout()));
        if (released > 0) {
            log.warn("Released {} task lease(s) held by engine nodes without a heartbeat", released);
        }
    }

    /** Claims and processes one batch of due tasks; returns how many were claimed. */
    private int processBatch() throws InterruptedException {
        OffsetDateTime now = lifecycle.now();
        List<Task> claimed = tasks.claim(nodeId, now, now.plus(properties.leaseDuration()), properties.batchSize());
        if (claimed.isEmpty()) {
            return 0;
        }
        try (ExecutorService workers = Executors.newVirtualThreadPerTaskExecutor()) {
            List<Future<?>> done = new ArrayList<>();
            for (Task task : claimed) {
                done.add(workers.submit(() -> process(task)));
            }
            for (Future<?> f : done) {
                try {
                    f.get();
                } catch (java.util.concurrent.ExecutionException e) {
                    log.error("Task processing failed unexpectedly", e.getCause());
                }
            }
        }
        return claimed.size();
    }

    /**
     * Processes every task that is due now, until none is left (tests and operators). Uses this
     * node's identity; safe while the background loop runs.
     */
    public int runDueTasks() {
        register();
        heartbeat(true);
        int total = 0;
        for (int round = 0; round < 200; round++) {
            int n;
            try {
                n = processBatch();
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
                break;
            }
            if (n == 0) {
                break;
            }
            total += n;
        }
        return total;
    }

    private void process(Task task) {
        try {
            TenantContext.runAs(task.tenantId(), () -> {
                switch (task.kind()) {
                    case ADVANCE -> {
                        if (advancer.dispatch(task.subjectId(), nodeId.toString())) {
                            advancer.advance(task.subjectId());
                        }
                    }
                    case TIMEOUT -> advancer.timeout(task.subjectId());
                    case DISPATCH_QUEUE -> queues.dispatch(task.subjectId());
                    case FIRE_TRIGGER -> triggers.fire(task.subjectId());
                    case WORKER_LEASE -> workerTasks.checkLease(task.subjectId());
                }
            });
            tasks.release(task.id(), nodeId);
        } catch (Exception e) {
            String message = e.getClass().getSimpleName() + (e.getMessage() == null ? "" : ": " + e.getMessage());
            log.warn("Engine task {} {} for {} failed (attempt {}): {}", task.kind(), task.id(), task.subjectId(),
                    task.attempts() + 1, message, e);
            if (task.kind() == EngineTasks.Kind.ADVANCE) {
                try {
                    boolean gaveUp = TenantContext.callAs(task.tenantId(),
                            () -> advancer.engineFailure(task.subjectId(), message, properties.maxEngineAttempts()));
                    if (gaveUp) {
                        tasks.drop(task.id());
                        return;
                    }
                } catch (Exception inner) {
                    log.error("Could not record engine failure for execution {}", task.subjectId(), inner);
                }
            }
            long seconds = Math.min(MAX_RETRY_DELAY.toSeconds(), 1L << Math.min(task.attempts() + 1, 20));
            tasks.failed(task.id(), nodeId, message.length() > 2000 ? message.substring(0, 2000) : message,
                    lifecycle.now().plusSeconds(seconds));
        }
    }

    @Override
    public int getPhase() {
        // Start after the web server and data source are ready; stop before them.
        return Integer.MAX_VALUE - 100;
    }
}
