package com.studioautomation.worker;

import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;

/**
 * The worker loop (ADR-0007): heartbeats, claiming tasks for each slot, running them, uploading
 * evidence and reporting results. Stops gracefully: no new claims, running tasks may finish within
 * the grace period.
 */
final class Agent {

    private final ControlPlane controlPlane;
    private final Map<String, Object> report;
    private final BrowserRunner browser;
    private final int slots;
    private final Duration heartbeatInterval;
    private final Duration grace;
    private final Map<UUID, AtomicBoolean> running = new ConcurrentHashMap<>();
    private final AtomicBoolean stopping = new AtomicBoolean();
    private final CountDownLatch stopped = new CountDownLatch(1);

    Agent(ControlPlane controlPlane, Map<String, Object> report, BrowserRunner browser, int slots,
          Duration heartbeatInterval, Duration grace) {
        this.controlPlane = controlPlane;
        this.report = report;
        this.browser = browser;
        this.slots = slots;
        this.heartbeatInterval = heartbeatInterval;
        this.grace = grace;
    }

    void run() throws InterruptedException {
        Runtime.getRuntime().addShutdownHook(new Thread(this::shutdown, "worker-shutdown"));
        try {
            heartbeat();
        } catch (Exception e) {
            log("First heartbeat failed: " + e.getMessage());
            if (e instanceof ControlPlane.ApiError a && (a.status() == 401 || a.status() == 400)) {
                throw new IllegalStateException("The control plane refused this worker: " + e.getMessage(), e);
            }
        }
        Thread.ofVirtual().name("heartbeat").start(() -> {
            while (!stopping.get()) {
                sleep(heartbeatInterval);
                try {
                    heartbeat();
                } catch (Exception e) {
                    log("Heartbeat failed: " + e.getMessage());
                }
            }
        });
        List<Thread> workers = new ArrayList<>();
        for (int i = 1; i <= slots; i++) {
            workers.add(Thread.ofVirtual().name("slot-" + i).start(this::slotLoop));
        }
        log("Worker running with " + slots + " slot(s), capabilities " + report.get("capabilities"));
        for (Thread t : workers) {
            t.join();
        }
        stopped.countDown();
    }

    private void shutdown() {
        if (!stopping.compareAndSet(false, true)) {
            return;
        }
        log("Stopping: no new tasks; waiting up to " + grace.toSeconds() + " s for " + running.size() + " running task(s).");
        try {
            if (!stopped.await(grace.toSeconds() + 25, TimeUnit.SECONDS)) {
                log("Grace period over; unfinished tasks will be reported UNKNOWN by the control plane.");
            }
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }
    }

    private void heartbeat() throws Exception {
        Map<String, Object> response = controlPlane.heartbeat(report, List.copyOf(running.keySet()));
        if (response.get("abort") instanceof List<?> abort) {
            for (Object id : abort) {
                AtomicBoolean flag = running.get(UUID.fromString(String.valueOf(id)));
                if (flag != null && flag.compareAndSet(false, true)) {
                    log("Task " + id + " was cancelled by the control plane.");
                }
            }
        }
    }

    private void slotLoop() {
        while (!stopping.get()) {
            try {
                Optional<Map<String, Object>> task = controlPlane.claim(20);
                if (task.isPresent()) {
                    execute(task.get());
                }
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
                return;
            } catch (Exception e) {
                log("Claim failed: " + e.getMessage());
                sleep(Duration.ofSeconds(5));
            }
        }
    }

    @SuppressWarnings("unchecked")
    private void execute(Map<String, Object> assignment) throws Exception {
        UUID taskId = UUID.fromString(String.valueOf(assignment.get("taskId")));
        String label = String.valueOf(assignment.get("label"));
        Map<String, Object> payload = (Map<String, Object>) assignment.get("payload");
        AtomicBoolean cancelled = new AtomicBoolean();
        running.put(taskId, cancelled);
        try {
            Map<String, Object> started = controlPlane.start(taskId);
            if (!Boolean.TRUE.equals(started.get("accepted"))) {
                log("Task " + taskId + " not started: " + started.get("message"));
                return;
            }
            log("Task " + taskId + " '" + label + "' started");
            Instant begin = Instant.now();
            BrowserRunner.Result result;
            if (payload != null && "browser".equals(payload.get("type"))) {
                result = browser.run(payload, cancelled::get);
            } else {
                result = new BrowserRunner.Result(false, Map.of(), "UnsupportedTask", "This worker cannot run task type '"
                        + (payload == null ? null : payload.get("type")) + "'.", false, List.of(), List.of());
            }
            for (BrowserRunner.Evidence e : result.evidence()) {
                upload(taskId, e.kind(), e.name(), e.content());
            }
            if (!result.log().isEmpty()) {
                upload(taskId, "LOG", "worker-log", String.join("\n", result.log()).getBytes(StandardCharsets.UTF_8));
            }
            Map<String, Object> body = new LinkedHashMap<>();
            body.put("status", result.succeeded() ? "SUCCEEDED" : "FAILED");
            body.put("outputs", result.outputs());
            body.put("errorCode", result.errorCode());
            body.put("errorMessage", result.errorMessage());
            body.put("infrastructureFailure", result.infrastructureFailure());
            Map<String, Object> response = controlPlane.result(taskId, body);
            log("Task " + taskId + " " + body.get("status") + " in " + Duration.between(begin, Instant.now()).toMillis()
                    + " ms" + (result.errorMessage() == null ? "" : ": " + result.errorMessage())
                    + (Boolean.TRUE.equals(response.get("accepted")) ? "" : " (not used: " + response.get("message") + ")"));
        } finally {
            running.remove(taskId);
        }
    }

    private void upload(UUID taskId, String kind, String name, byte[] content) {
        try {
            controlPlane.evidence(taskId, kind, name, content);
        } catch (Exception e) {
            log("Evidence '" + name + "' for task " + taskId + " was not stored: " + e.getMessage());
        }
    }

    private static void sleep(Duration d) {
        try {
            Thread.sleep(d);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }
    }

    static void log(String message) {
        System.out.println(Instant.now() + " " + message);
    }
}
