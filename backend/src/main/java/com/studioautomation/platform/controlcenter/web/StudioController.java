package com.studioautomation.platform.controlcenter.web;

import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.Map;
import java.util.UUID;

import jakarta.validation.Valid;
import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Size;
import org.springframework.http.ContentDisposition;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;
import tools.jackson.databind.JsonNode;

import com.studioautomation.platform.controlcenter.internal.AutomationService.VersionView;
import com.studioautomation.platform.controlcenter.internal.StudioService;
import com.studioautomation.platform.controlcenter.internal.StudioService.Catalog;
import com.studioautomation.platform.controlcenter.internal.StudioService.Comparison;
import com.studioautomation.platform.controlcenter.internal.StudioService.DebugRunRequest;
import com.studioautomation.platform.controlcenter.internal.StudioService.DebugRunView;
import com.studioautomation.platform.controlcenter.internal.StudioService.DraftView;
import com.studioautomation.platform.controlcenter.internal.StudioService.Export;
import com.studioautomation.platform.controlcenter.internal.StudioService.VersionDetail;
import com.studioautomation.platform.workflow.ValidationIssue;

/** Studio API: the workflow draft of an automation, validation, debug runs, publishing and comparison. */
@RestController
@RequestMapping("/api/v1/tenants/{tenantId}")
class StudioController {

    private final StudioService studio;

    StudioController(StudioService studio) {
        this.studio = studio;
    }

    record SaveDraftRequest(@NotNull JsonNode definition, Long version) {
    }

    record ValidateRequest(@NotNull JsonNode definition) {
    }

    record PublishRequest(@Size(max = 4000) String changeNotes, @NotNull Long draftVersion) {
    }

    record DebugRequest(JsonNode definition, String source, Map<String, Object> inputs, UUID environmentId,
                        @Size(max = 200) List<String> breakpoints, @Min(0) @Max(100_000) Integer skipBreakpointHits) {
    }

    @GetMapping("/studio/catalog")
    Catalog catalog(@PathVariable UUID tenantId) {
        return studio.catalog();
    }

    @GetMapping("/automations/{automationId}/workflow")
    DraftView draft(@PathVariable UUID tenantId, @PathVariable UUID automationId) {
        return studio.draft(automationId);
    }

    @PutMapping("/automations/{automationId}/workflow")
    DraftView saveDraft(@PathVariable UUID tenantId, @PathVariable UUID automationId,
                        @Valid @RequestBody SaveDraftRequest request) {
        return studio.saveDraft(automationId, request.definition(), request.version());
    }

    @PostMapping("/automations/{automationId}/workflow/validate")
    List<ValidationIssue> validate(@PathVariable UUID tenantId, @PathVariable UUID automationId,
                                   @Valid @RequestBody ValidateRequest request) {
        return studio.validate(automationId, request.definition());
    }

    @PostMapping("/automations/{automationId}/workflow/debug-runs")
    DebugRunView debugRun(@PathVariable UUID tenantId, @PathVariable UUID automationId,
                          @Valid @RequestBody DebugRequest request) {
        return studio.debugRun(automationId, new DebugRunRequest(request.definition(), request.source(),
                request.inputs(), request.environmentId(), request.breakpoints(),
                request.skipBreakpointHits() == null ? 0 : request.skipBreakpointHits()));
    }

    @GetMapping("/automations/{automationId}/workflow/compare")
    Comparison compare(@PathVariable UUID tenantId, @PathVariable UUID automationId,
                       @RequestParam String from, @RequestParam String to) {
        return studio.compare(automationId, from, to);
    }

    /** Downloads the canonical definition ("draft" or a version id) as a JSON file for Git or import. */
    @GetMapping("/automations/{automationId}/workflow/export")
    ResponseEntity<byte[]> export(@PathVariable UUID tenantId, @PathVariable UUID automationId,
                                  @RequestParam(defaultValue = StudioService.DRAFT) String source) {
        Export export = studio.export(automationId, source);
        return ResponseEntity.ok()
                .contentType(MediaType.APPLICATION_JSON)
                .header(HttpHeaders.CONTENT_DISPOSITION,
                        ContentDisposition.attachment().filename(export.fileName()).build().toString())
                .body(export.json().getBytes(StandardCharsets.UTF_8));
    }

    /** Publishes the saved draft as a new, immutable version. */
    @PostMapping("/automations/{automationId}/versions")
    @ResponseStatus(HttpStatus.CREATED)
    VersionView publish(@PathVariable UUID tenantId, @PathVariable UUID automationId,
                        @Valid @RequestBody PublishRequest request) {
        return studio.publish(automationId, request.changeNotes(), request.draftVersion());
    }

    @GetMapping("/automations/{automationId}/versions/{versionId}")
    VersionDetail version(@PathVariable UUID tenantId, @PathVariable UUID automationId, @PathVariable UUID versionId) {
        return studio.version(automationId, versionId);
    }
}
