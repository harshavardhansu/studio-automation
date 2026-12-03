package com.studioautomation.platform.controlcenter.web;

import java.util.List;
import java.util.UUID;

import jakarta.validation.Valid;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;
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

import com.studioautomation.platform.controlcenter.internal.AutomationService;
import com.studioautomation.platform.controlcenter.internal.AutomationService.AutomationInput;
import com.studioautomation.platform.controlcenter.internal.AutomationService.AutomationView;
import com.studioautomation.platform.controlcenter.internal.AutomationService.VersionView;
import com.studioautomation.platform.controlcenter.internal.DashboardService;
import com.studioautomation.platform.controlcenter.internal.DashboardService.Dashboard;
import com.studioautomation.platform.controlcenter.internal.EnvironmentService;
import com.studioautomation.platform.controlcenter.internal.EnvironmentService.EnvironmentView;
import com.studioautomation.platform.controlcenter.internal.WorkspaceService;
import com.studioautomation.platform.controlcenter.internal.WorkspaceService.ProjectView;
import com.studioautomation.platform.controlcenter.internal.WorkspaceService.WorkspaceView;
import com.studioautomation.platform.shared.web.PageResponse;

/** Control Center API: dashboard, workspaces, projects, environments, automations and versions. */
@RestController
@RequestMapping("/api/v1/tenants/{tenantId}")
class ControlCenterController {

    static final String LIFECYCLE = "ACTIVE|ARCHIVED";
    static final String CRITICALITY = "LOW|MEDIUM|HIGH|CRITICAL";

    private final DashboardService dashboard;
    private final WorkspaceService workspaces;
    private final EnvironmentService environments;
    private final AutomationService automations;

    ControlCenterController(DashboardService dashboard, WorkspaceService workspaces, EnvironmentService environments,
                            AutomationService automations) {
        this.dashboard = dashboard;
        this.workspaces = workspaces;
        this.environments = environments;
        this.automations = automations;
    }

    record CreateNamedRequest(@NotBlank @Size(max = 100) String name, @Size(max = 2000) String description) {
    }

    record UpdateNamedRequest(@NotBlank @Size(max = 100) String name, @Size(max = 2000) String description,
                              @NotNull @Pattern(regexp = LIFECYCLE) String status, @NotNull Long version) {
    }

    record CreateEnvironmentRequest(@NotBlank @Size(max = 100) String name,
                                    @NotNull @Pattern(regexp = "DEVELOPMENT|TEST|STAGING|PRODUCTION") String type,
                                    @Size(max = 2000) String description) {
    }

    record AutomationRequest(@NotBlank @Size(max = 150) String name, @Size(max = 4000) String description,
                             @Size(max = 200) String businessProcess,
                             @NotNull @Pattern(regexp = CRITICALITY) String criticality,
                             UUID ownerUserId, @Size(max = 20) List<String> tags) {
        AutomationInput toInput() {
            return new AutomationInput(name, description, businessProcess, criticality, ownerUserId, tags);
        }
    }

    record UpdateAutomationRequest(@NotBlank @Size(max = 150) String name, @Size(max = 4000) String description,
                                   @Size(max = 200) String businessProcess,
                                   @NotNull @Pattern(regexp = CRITICALITY) String criticality,
                                   UUID ownerUserId, @Size(max = 20) List<String> tags,
                                   @NotNull @Pattern(regexp = LIFECYCLE) String status, @NotNull Long version) {
    }

    record CreateVersionRequest(@Size(max = 4000) String changeNotes) {
    }

    @GetMapping("/dashboard")
    Dashboard dashboard(@PathVariable UUID tenantId) {
        return dashboard.get();
    }

    @GetMapping("/workspaces")
    List<WorkspaceView> workspaces(@PathVariable UUID tenantId) {
        return workspaces.list();
    }

    @PostMapping("/workspaces")
    @ResponseStatus(HttpStatus.CREATED)
    WorkspaceView createWorkspace(@PathVariable UUID tenantId, @Valid @RequestBody CreateNamedRequest request) {
        return workspaces.create(request.name(), request.description());
    }

    @GetMapping("/workspaces/{workspaceId}")
    WorkspaceView workspace(@PathVariable UUID tenantId, @PathVariable UUID workspaceId) {
        return workspaces.get(workspaceId);
    }

    @PatchMapping("/workspaces/{workspaceId}")
    WorkspaceView updateWorkspace(@PathVariable UUID tenantId, @PathVariable UUID workspaceId,
                                  @Valid @RequestBody UpdateNamedRequest request) {
        return workspaces.update(workspaceId, request.name(), request.description(), request.status(), request.version());
    }

    @GetMapping("/workspaces/{workspaceId}/projects")
    List<ProjectView> projects(@PathVariable UUID tenantId, @PathVariable UUID workspaceId) {
        return workspaces.projects(workspaceId);
    }

    @PostMapping("/workspaces/{workspaceId}/projects")
    @ResponseStatus(HttpStatus.CREATED)
    ProjectView createProject(@PathVariable UUID tenantId, @PathVariable UUID workspaceId,
                              @Valid @RequestBody CreateNamedRequest request) {
        return workspaces.createProject(workspaceId, request.name(), request.description());
    }

    @GetMapping("/projects/{projectId}")
    ProjectView project(@PathVariable UUID tenantId, @PathVariable UUID projectId) {
        return workspaces.getProject(projectId);
    }

    @PatchMapping("/projects/{projectId}")
    ProjectView updateProject(@PathVariable UUID tenantId, @PathVariable UUID projectId,
                              @Valid @RequestBody UpdateNamedRequest request) {
        return workspaces.updateProject(projectId, request.name(), request.description(), request.status(), request.version());
    }

    @GetMapping("/environments")
    List<EnvironmentView> environments(@PathVariable UUID tenantId) {
        return environments.list();
    }

    @PostMapping("/environments")
    @ResponseStatus(HttpStatus.CREATED)
    EnvironmentView createEnvironment(@PathVariable UUID tenantId, @Valid @RequestBody CreateEnvironmentRequest request) {
        return environments.create(request.name(), request.type(), request.description());
    }

    @PatchMapping("/environments/{environmentId}")
    EnvironmentView updateEnvironment(@PathVariable UUID tenantId, @PathVariable UUID environmentId,
                                      @Valid @RequestBody UpdateNamedRequest request) {
        return environments.update(environmentId, request.name(), request.description(), request.status(), request.version());
    }

    @GetMapping("/automations")
    PageResponse<AutomationView> automations(@PathVariable UUID tenantId,
                                             @RequestParam(required = false) UUID workspaceId,
                                             @RequestParam(required = false) UUID projectId,
                                             @RequestParam(required = false) String q,
                                             @RequestParam(required = false) @Pattern(regexp = LIFECYCLE) String status,
                                             @RequestParam(defaultValue = "0") int page,
                                             @RequestParam(defaultValue = "25") int size) {
        return automations.search(workspaceId, projectId, q, status, page, size);
    }

    @PostMapping("/projects/{projectId}/automations")
    @ResponseStatus(HttpStatus.CREATED)
    AutomationView createAutomation(@PathVariable UUID tenantId, @PathVariable UUID projectId,
                                    @Valid @RequestBody AutomationRequest request) {
        return automations.create(projectId, request.toInput());
    }

    @GetMapping("/automations/{automationId}")
    AutomationView automation(@PathVariable UUID tenantId, @PathVariable UUID automationId) {
        return automations.get(automationId);
    }

    @PatchMapping("/automations/{automationId}")
    AutomationView updateAutomation(@PathVariable UUID tenantId, @PathVariable UUID automationId,
                                    @Valid @RequestBody UpdateAutomationRequest request) {
        return automations.update(automationId,
                new AutomationInput(request.name(), request.description(), request.businessProcess(), request.criticality(),
                        request.ownerUserId(), request.tags()),
                request.status(), request.version());
    }

    @GetMapping("/automations/{automationId}/versions")
    List<VersionView> versions(@PathVariable UUID tenantId, @PathVariable UUID automationId) {
        return automations.versions(automationId);
    }

    @PostMapping("/automations/{automationId}/versions")
    @ResponseStatus(HttpStatus.CREATED)
    VersionView createVersion(@PathVariable UUID tenantId, @PathVariable UUID automationId,
                              @Valid @RequestBody CreateVersionRequest request) {
        return automations.createVersion(automationId, request.changeNotes());
    }

    @PostMapping("/automations/{automationId}/versions/{versionId}/retire")
    VersionView retireVersion(@PathVariable UUID tenantId, @PathVariable UUID automationId, @PathVariable UUID versionId) {
        return automations.retireVersion(automationId, versionId);
    }
}
