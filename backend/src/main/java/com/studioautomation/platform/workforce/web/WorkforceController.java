package com.studioautomation.platform.workforce.web;

import java.util.List;
import java.util.UUID;

import jakarta.validation.constraints.NotNull;

import org.springframework.http.HttpStatus;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PatchMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;

import com.studioautomation.platform.workforce.WorkerRegistry.AgentReport;
import com.studioautomation.platform.workforce.internal.WorkerService;
import com.studioautomation.platform.workforce.internal.WorkerService.CreatedWorker;
import com.studioautomation.platform.workforce.internal.WorkerService.Registration;
import com.studioautomation.platform.workforce.internal.WorkerService.WorkerEventView;
import com.studioautomation.platform.workforce.internal.WorkerService.WorkerInput;
import com.studioautomation.platform.workforce.internal.WorkerService.WorkerView;

/** Worker management for tenant members, and registration for the worker program. */
@RestController
@RequestMapping("/api/v1")
class WorkforceController {

    private final WorkerService workers;

    WorkforceController(WorkerService workers) {
        this.workers = workers;
    }

    @GetMapping("/tenants/{tenantId}/workers")
    List<WorkerView> list(@PathVariable UUID tenantId) {
        return workers.list();
    }

    @PostMapping("/tenants/{tenantId}/workers")
    @ResponseStatus(HttpStatus.CREATED)
    CreatedWorker create(@PathVariable UUID tenantId, @RequestBody WorkerInput input) {
        return workers.create(input);
    }

    @GetMapping("/tenants/{tenantId}/workers/{workerId}")
    WorkerView get(@PathVariable UUID tenantId, @PathVariable UUID workerId) {
        return workers.get(workerId);
    }

    record UpdateWorkerRequest(@NotNull WorkerInput worker, long version) {
    }

    @PatchMapping("/tenants/{tenantId}/workers/{workerId}")
    WorkerView update(@PathVariable UUID tenantId, @PathVariable UUID workerId, @RequestBody UpdateWorkerRequest request) {
        return workers.update(workerId, request.worker(), request.version());
    }

    @GetMapping("/tenants/{tenantId}/workers/{workerId}/events")
    List<WorkerEventView> events(@PathVariable UUID tenantId, @PathVariable UUID workerId,
                                 @RequestParam(defaultValue = "100") int limit) {
        return workers.events(workerId, limit);
    }

    @PostMapping("/tenants/{tenantId}/workers/{workerId}/registration-key")
    CreatedWorker registrationKey(@PathVariable UUID tenantId, @PathVariable UUID workerId) {
        return workers.issueRegistrationKey(workerId);
    }

    record MaintenanceRequest(boolean enabled) {
    }

    @PostMapping("/tenants/{tenantId}/workers/{workerId}/maintenance")
    WorkerView maintenance(@PathVariable UUID tenantId, @PathVariable UUID workerId,
                           @RequestBody MaintenanceRequest request) {
        return workers.setMaintenance(workerId, request.enabled());
    }

    record QuarantineRequest(String reason) {
    }

    @PostMapping("/tenants/{tenantId}/workers/{workerId}/quarantine")
    WorkerView quarantine(@PathVariable UUID tenantId, @PathVariable UUID workerId,
                          @RequestBody(required = false) QuarantineRequest request) {
        return workers.quarantine(workerId, request == null ? null : request.reason());
    }

    @PostMapping("/tenants/{tenantId}/workers/{workerId}/release")
    WorkerView release(@PathVariable UUID tenantId, @PathVariable UUID workerId) {
        return workers.release(workerId);
    }

    @PostMapping("/tenants/{tenantId}/workers/{workerId}/revoke")
    WorkerView revoke(@PathVariable UUID tenantId, @PathVariable UUID workerId) {
        return workers.revoke(workerId);
    }

    // Worker program -----------------------------------------------------------------------------

    record RegisterRequest(String registrationKey, AgentReport agent) {
    }

    @PostMapping("/worker/register")
    Registration register(@RequestBody RegisterRequest request) {
        return workers.register(request.registrationKey(), request.agent());
    }
}
