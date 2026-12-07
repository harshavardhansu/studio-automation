package com.studioautomation.platform.orchestration.web;

import java.math.BigDecimal;
import java.time.LocalDate;
import java.time.OffsetDateTime;
import java.util.List;
import java.util.Map;
import java.util.UUID;

import jakarta.validation.Valid;
import jakarta.validation.constraints.DecimalMax;
import jakarta.validation.constraints.DecimalMin;
import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PatchMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;

import com.studioautomation.platform.orchestration.internal.ApprovalService;
import com.studioautomation.platform.orchestration.internal.ApprovalService.ApprovalView;
import com.studioautomation.platform.orchestration.internal.ExecutionService;
import com.studioautomation.platform.orchestration.internal.ExecutionService.ExecutionDetail;
import com.studioautomation.platform.orchestration.internal.ExecutionService.ExecutionView;
import com.studioautomation.platform.orchestration.internal.ExecutionService.LogView;
import com.studioautomation.platform.orchestration.internal.ExecutionService.StepView;
import com.studioautomation.platform.orchestration.internal.ExecutionService.Summary;
import com.studioautomation.platform.orchestration.internal.QueueService;
import com.studioautomation.platform.orchestration.internal.QueueService.ItemDetail;
import com.studioautomation.platform.orchestration.internal.QueueService.ItemView;
import com.studioautomation.platform.orchestration.internal.QueueService.QueueInput;
import com.studioautomation.platform.orchestration.internal.QueueService.QueueView;
import com.studioautomation.platform.orchestration.internal.TriggerService;
import com.studioautomation.platform.orchestration.internal.TriggerService.TriggerEventView;
import com.studioautomation.platform.orchestration.internal.TriggerService.TriggerInput;
import com.studioautomation.platform.orchestration.internal.TriggerService.TriggerView;
import com.studioautomation.platform.shared.web.PageResponse;

/** Orchestration API: executions, approvals, work queues and triggers. */
@RestController
@RequestMapping("/api/v1/tenants/{tenantId}")
class OrchestrationController {

    static final String ARGUMENT = "^[A-Za-z_][A-Za-z0-9_]{0,63}$";

    private final ExecutionService executions;
    private final ApprovalService approvals;
    private final QueueService queues;
    private final TriggerService triggers;

    OrchestrationController(ExecutionService executions, ApprovalService approvals, QueueService queues,
                            TriggerService triggers) {
        this.executions = executions;
        this.approvals = approvals;
        this.queues = queues;
        this.triggers = triggers;
    }

    // ------------------------------------------------------------------------------------------
    // Executions
    // ------------------------------------------------------------------------------------------

    record StartExecutionRequest(@NotNull UUID automationId, @Min(1) Integer versionNumber, UUID environmentId,
                                 Map<String, Object> inputs, @Min(0) @Max(100) Integer priority) {
    }

    @PostMapping("/executions")
    ResponseEntity<ExecutionView> start(@PathVariable UUID tenantId, @Valid @RequestBody StartExecutionRequest request,
                                        @RequestHeader(name = "Idempotency-Key", required = false) String idempotencyKey) {
        ExecutionService.Started started = executions.start(new ExecutionService.StartRequest(request.automationId(),
                request.versionNumber(), request.environmentId(), request.inputs(), request.priority()), idempotencyKey);
        return ResponseEntity.status(started.created() ? HttpStatus.CREATED : HttpStatus.OK).body(started.execution());
    }

    @GetMapping("/executions")
    PageResponse<ExecutionView> executions(@PathVariable UUID tenantId,
                                           @RequestParam(required = false) UUID automationId,
                                           @RequestParam(required = false) List<String> status,
                                           @RequestParam(required = false) UUID workspaceId,
                                           @RequestParam(defaultValue = "0") int page,
                                           @RequestParam(defaultValue = "50") int size) {
        try {
            return executions.list(automationId, status, workspaceId, page, size);
        } catch (IllegalArgumentException e) {
            throw com.studioautomation.platform.shared.web.ApiException.badRequest("Unknown execution status.");
        }
    }

    @GetMapping("/executions/summary")
    Summary summary(@PathVariable UUID tenantId) {
        return executions.summary();
    }

    @GetMapping("/executions/{executionId}")
    ExecutionDetail execution(@PathVariable UUID tenantId, @PathVariable UUID executionId) {
        return executions.get(executionId);
    }

    @GetMapping("/executions/{executionId}/steps")
    List<StepView> steps(@PathVariable UUID tenantId, @PathVariable UUID executionId) {
        return executions.steps(executionId);
    }

    @GetMapping("/executions/{executionId}/logs")
    List<LogView> logs(@PathVariable UUID tenantId, @PathVariable UUID executionId) {
        return executions.logs(executionId);
    }

    @GetMapping("/executions/{executionId}/approvals")
    List<ApprovalView> executionApprovals(@PathVariable UUID tenantId, @PathVariable UUID executionId) {
        executions.get(executionId);
        return approvals.forExecution(executionId);
    }

    record CancelRequest(@Size(max = 500) String reason) {
    }

    @PostMapping("/executions/{executionId}/cancel")
    ExecutionView cancel(@PathVariable UUID tenantId, @PathVariable UUID executionId,
                         @Valid @RequestBody(required = false) CancelRequest request) {
        return executions.cancel(executionId, request == null ? null : request.reason());
    }

    @PostMapping("/executions/{executionId}/pause")
    ExecutionView pause(@PathVariable UUID tenantId, @PathVariable UUID executionId) {
        return executions.pause(executionId);
    }

    @PostMapping("/executions/{executionId}/resume")
    ExecutionView resume(@PathVariable UUID tenantId, @PathVariable UUID executionId) {
        return executions.resume(executionId);
    }

    @PostMapping("/executions/{executionId}/rerun")
    @ResponseStatus(HttpStatus.CREATED)
    ExecutionView rerun(@PathVariable UUID tenantId, @PathVariable UUID executionId) {
        return executions.rerun(executionId);
    }

    // ------------------------------------------------------------------------------------------
    // Approvals
    // ------------------------------------------------------------------------------------------

    @GetMapping("/approvals")
    List<ApprovalView> inbox(@PathVariable UUID tenantId) {
        return approvals.inbox();
    }

    record DecisionRequest(@NotNull @Pattern(regexp = "APPROVED|REJECTED") String decision,
                           @Size(max = 4000) String comment) {
    }

    @PostMapping("/approvals/{approvalId}/decision")
    ApprovalView decide(@PathVariable UUID tenantId, @PathVariable UUID approvalId,
                        @Valid @RequestBody DecisionRequest request) {
        return approvals.decide(approvalId, new ApprovalService.Decision(request.decision(), request.comment()));
    }

    // ------------------------------------------------------------------------------------------
    // Queues
    // ------------------------------------------------------------------------------------------

    record QueueRequest(@NotBlank @Size(max = 100) String name, @Size(max = 2000) String description,
                        @NotNull UUID automationId, @NotNull @Min(1) Integer versionNumber, UUID environmentId,
                        @NotNull @Pattern(regexp = ARGUMENT) String itemArgument,
                        @NotNull @Min(1) @Max(100) Integer maxConcurrency, @NotNull @Min(1) @Max(20) Integer maxAttempts,
                        @NotNull @Min(0) @Max(86400) Integer retryInitialSeconds,
                        @NotNull @DecimalMin("1") @DecimalMax("10") BigDecimal retryBackoff) {
        QueueInput toInput() {
            return new QueueInput(name, description, automationId, versionNumber, environmentId, itemArgument,
                    maxConcurrency, maxAttempts, retryInitialSeconds, retryBackoff);
        }
    }

    record UpdateQueueRequest(@NotNull @Valid QueueRequest queue,
                              @NotNull @Pattern(regexp = "ACTIVE|PAUSED|ARCHIVED") String status,
                              @NotNull Long version) {
    }

    @GetMapping("/queues")
    List<QueueView> queues(@PathVariable UUID tenantId) {
        return queues.list();
    }

    @PostMapping("/queues")
    @ResponseStatus(HttpStatus.CREATED)
    QueueView createQueue(@PathVariable UUID tenantId, @Valid @RequestBody QueueRequest request) {
        return queues.create(request.toInput());
    }

    @GetMapping("/queues/{queueId}")
    QueueView queue(@PathVariable UUID tenantId, @PathVariable UUID queueId) {
        return queues.get(queueId);
    }

    @PatchMapping("/queues/{queueId}")
    QueueView updateQueue(@PathVariable UUID tenantId, @PathVariable UUID queueId,
                          @Valid @RequestBody UpdateQueueRequest request) {
        return queues.update(queueId, request.queue().toInput(), request.status(), request.version());
    }

    record AddItemRequest(@Size(max = 200) String reference, @NotNull Object payload, @Min(0) @Max(100) Integer priority) {
    }

    @GetMapping("/queues/{queueId}/items")
    PageResponse<ItemView> items(@PathVariable UUID tenantId, @PathVariable UUID queueId,
                                 @RequestParam(required = false) List<String> status,
                                 @RequestParam(defaultValue = "0") int page, @RequestParam(defaultValue = "50") int size) {
        return queues.items(queueId, status, page, size);
    }

    @PostMapping("/queues/{queueId}/items")
    @ResponseStatus(HttpStatus.CREATED)
    ItemView addItem(@PathVariable UUID tenantId, @PathVariable UUID queueId, @Valid @RequestBody AddItemRequest request) {
        return queues.addItem(queueId, request.reference(), request.payload(), request.priority());
    }

    @GetMapping("/work-items/{itemId}")
    ItemDetail item(@PathVariable UUID tenantId, @PathVariable UUID itemId) {
        return queues.itemDetail(itemId);
    }

    @PostMapping("/work-items/{itemId}/requeue")
    ItemView requeue(@PathVariable UUID tenantId, @PathVariable UUID itemId) {
        return queues.requeue(itemId);
    }

    @PostMapping("/work-items/{itemId}/cancel")
    ItemView cancelItem(@PathVariable UUID tenantId, @PathVariable UUID itemId) {
        return queues.cancelItem(itemId);
    }

    // ------------------------------------------------------------------------------------------
    // Triggers
    // ------------------------------------------------------------------------------------------

    record TriggerRequest(@NotBlank @Size(max = 100) String name, @NotNull UUID automationId,
                          @NotNull @Min(1) Integer versionNumber, UUID environmentId,
                          @NotNull @Pattern(regexp = "SCHEDULE|COMPLETION") String kind, Map<String, Object> inputs,
                          @Pattern(regexp = "ONCE|CRON") String scheduleType, OffsetDateTime runAt,
                          @Size(max = 200) String cron, @Size(max = 64) String timeZone, OffsetDateTime startAt,
                          OffsetDateTime endAt, @Size(max = 366) List<LocalDate> excludedDates,
                          @Pattern(regexp = "SKIP|RUN_ONCE") String misfirePolicy, UUID sourceAutomationId,
                          @Size(max = 5) List<String> sourceStatuses, @Pattern(regexp = ARGUMENT) String upstreamArgument) {
        TriggerInput toInput() {
            return new TriggerInput(name, automationId, versionNumber, environmentId, kind, inputs, scheduleType, runAt,
                    cron, timeZone, startAt, endAt, excludedDates, misfirePolicy, sourceAutomationId, sourceStatuses,
                    upstreamArgument);
        }
    }

    record UpdateTriggerRequest(@NotNull @Valid TriggerRequest trigger, @NotNull Long version) {
    }

    record CronPreviewRequest(@NotBlank @Size(max = 200) String cron, @Size(max = 64) String timeZone) {
    }

    @GetMapping("/triggers")
    List<TriggerView> triggers(@PathVariable UUID tenantId, @RequestParam(required = false) UUID automationId) {
        return triggers.list(automationId);
    }

    @PostMapping("/triggers")
    @ResponseStatus(HttpStatus.CREATED)
    TriggerView createTrigger(@PathVariable UUID tenantId, @Valid @RequestBody TriggerRequest request) {
        return triggers.create(request.toInput());
    }

    @GetMapping("/triggers/{triggerId}")
    TriggerView trigger(@PathVariable UUID tenantId, @PathVariable UUID triggerId) {
        return triggers.get(triggerId);
    }

    @PutMapping("/triggers/{triggerId}")
    TriggerView updateTrigger(@PathVariable UUID tenantId, @PathVariable UUID triggerId,
                              @Valid @RequestBody UpdateTriggerRequest request) {
        return triggers.update(triggerId, request.trigger().toInput(), request.version());
    }

    @PostMapping("/triggers/{triggerId}/enable")
    TriggerView enable(@PathVariable UUID tenantId, @PathVariable UUID triggerId) {
        return triggers.setEnabled(triggerId, true);
    }

    @PostMapping("/triggers/{triggerId}/disable")
    TriggerView disable(@PathVariable UUID tenantId, @PathVariable UUID triggerId) {
        return triggers.setEnabled(triggerId, false);
    }

    @GetMapping("/triggers/{triggerId}/events")
    List<TriggerEventView> triggerEvents(@PathVariable UUID tenantId, @PathVariable UUID triggerId) {
        return triggers.events(triggerId);
    }

    @PostMapping("/triggers/cron-preview")
    List<OffsetDateTime> cronPreview(@PathVariable UUID tenantId, @Valid @RequestBody CronPreviewRequest request) {
        return triggers.preview(request.cron(), request.timeZone(), 5);
    }
}
