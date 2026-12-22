package com.studioautomation.platform.orchestration.web;

import java.util.List;
import java.util.UUID;

import org.springframework.http.CacheControl;
import org.springframework.http.ContentDisposition;
import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import com.studioautomation.platform.orchestration.internal.WorkerTasks;
import com.studioautomation.platform.orchestration.internal.WorkerTasks.Assignment;
import com.studioautomation.platform.orchestration.internal.WorkerTasks.EvidenceResponse;
import com.studioautomation.platform.orchestration.internal.WorkerTasks.EvidenceView;
import com.studioautomation.platform.orchestration.internal.WorkerTasks.HeartbeatResponse;
import com.studioautomation.platform.orchestration.internal.WorkerTasks.ResultRequest;
import com.studioautomation.platform.orchestration.internal.WorkerTasks.ResultResponse;
import com.studioautomation.platform.orchestration.internal.WorkerTasks.WorkerTaskView;
import com.studioautomation.platform.workforce.WorkerRegistry;
import com.studioautomation.platform.workforce.WorkerRegistry.AgentReport;

/**
 * Worker tasks (ADR-0007). {@code /api/v1/worker/**} is called by the worker program with worker
 * credentials; the tenant routes are for members.
 */
@RestController
@RequestMapping("/api/v1")
class WorkerAgentController {

    private final WorkerTasks tasks;
    private final WorkerRegistry workers;

    WorkerAgentController(WorkerTasks tasks, WorkerRegistry workers) {
        this.tasks = tasks;
        this.workers = workers;
    }

    record HeartbeatRequest(AgentReport agent, List<UUID> runningTaskIds) {
    }

    @PostMapping("/worker/heartbeat")
    HeartbeatResponse heartbeat(@RequestBody HeartbeatRequest request) {
        return tasks.heartbeat(workers.current(), request.agent(), request.runningTaskIds());
    }

    @PostMapping("/worker/tasks/claim")
    ResponseEntity<Assignment> claim(@RequestParam(defaultValue = "20") int waitSeconds) throws InterruptedException {
        return tasks.claim(workers.current(), waitSeconds).map(ResponseEntity::ok)
                .orElseGet(() -> ResponseEntity.noContent().build());
    }

    @PostMapping("/worker/tasks/{taskId}/start")
    ResultResponse start(@PathVariable UUID taskId) {
        return tasks.start(workers.current(), taskId);
    }

    @PostMapping(value = "/worker/tasks/{taskId}/evidence",
            consumes = {MediaType.IMAGE_PNG_VALUE, MediaType.TEXT_PLAIN_VALUE, MediaType.APPLICATION_OCTET_STREAM_VALUE})
    EvidenceResponse evidence(@PathVariable UUID taskId, @RequestParam String kind, @RequestParam String name,
                              @RequestHeader(HttpHeaders.CONTENT_TYPE) String contentType, @RequestBody byte[] content) {
        return tasks.evidence(workers.current(), taskId, kind, name, contentType, content);
    }

    @PostMapping("/worker/tasks/{taskId}/result")
    ResultResponse result(@PathVariable UUID taskId, @RequestBody ResultRequest request) {
        return tasks.result(workers.current(), taskId, request);
    }

    // Members ------------------------------------------------------------------------------------

    @GetMapping("/tenants/{tenantId}/executions/{executionId}/worker-tasks")
    List<WorkerTaskView> executionTasks(@PathVariable UUID tenantId, @PathVariable UUID executionId) {
        return tasks.forExecution(executionId);
    }

    @GetMapping("/tenants/{tenantId}/workers/{workerId}/tasks")
    List<WorkerTaskView> workerTasks(@PathVariable UUID tenantId, @PathVariable UUID workerId,
                                     @RequestParam(defaultValue = "50") int limit) {
        return tasks.forWorker(workerId, limit);
    }

    @GetMapping("/tenants/{tenantId}/executions/{executionId}/evidence")
    List<EvidenceView> evidence(@PathVariable UUID tenantId, @PathVariable UUID executionId) {
        return tasks.evidence(executionId);
    }

    @GetMapping("/tenants/{tenantId}/executions/{executionId}/evidence/{evidenceId}/content")
    ResponseEntity<byte[]> evidenceContent(@PathVariable UUID tenantId, @PathVariable UUID executionId,
                                           @PathVariable UUID evidenceId) {
        var content = tasks.evidenceContent(executionId, evidenceId);
        return ResponseEntity.ok().contentType(MediaType.parseMediaType(content.contentType()))
                .cacheControl(CacheControl.noStore())
                .header("X-Content-Type-Options", "nosniff")
                .header(HttpHeaders.CONTENT_DISPOSITION, ContentDisposition.inline().filename(content.name()
                        + ("image/png".equals(content.contentType()) ? ".png" : ".txt")).build().toString())
                .body(content.content());
    }
}
