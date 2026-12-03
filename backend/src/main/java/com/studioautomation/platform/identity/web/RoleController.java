package com.studioautomation.platform.identity.web;

import java.util.List;
import java.util.UUID;

import jakarta.validation.Valid;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotEmpty;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Size;
import org.springframework.http.HttpStatus;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;

import com.studioautomation.platform.identity.internal.RoleService;
import com.studioautomation.platform.identity.internal.RoleService.AssignmentView;
import com.studioautomation.platform.identity.internal.RoleService.PermissionView;
import com.studioautomation.platform.identity.internal.RoleService.RoleView;

/** Permission catalog, roles and role assignments. */
@RestController
@RequestMapping("/api/v1/tenants/{tenantId}")
class RoleController {

    private final RoleService roles;

    RoleController(RoleService roles) {
        this.roles = roles;
    }

    record CreateRoleRequest(@NotBlank @Size(max = 100) String name, @Size(max = 500) String description,
                             @NotEmpty List<String> permissions) {
    }

    record UpdateRoleRequest(@NotBlank @Size(max = 100) String name, @Size(max = 500) String description,
                             @NotEmpty List<String> permissions, @NotNull Long version) {
    }

    record AssignRoleRequest(@NotNull UUID roleId, UUID userId, UUID groupId, UUID workspaceId) {
    }

    @GetMapping("/permissions")
    List<PermissionView> permissions(@PathVariable UUID tenantId) {
        return roles.permissionCatalog();
    }

    @GetMapping("/roles")
    List<RoleView> list(@PathVariable UUID tenantId) {
        return roles.roles();
    }

    @PostMapping("/roles")
    @ResponseStatus(HttpStatus.CREATED)
    RoleView create(@PathVariable UUID tenantId, @Valid @RequestBody CreateRoleRequest request) {
        return roles.createRole(request.name(), request.description(), request.permissions());
    }

    @PutMapping("/roles/{roleId}")
    RoleView update(@PathVariable UUID tenantId, @PathVariable UUID roleId, @Valid @RequestBody UpdateRoleRequest request) {
        return roles.updateRole(roleId, request.name(), request.description(), request.permissions(), request.version());
    }

    @DeleteMapping("/roles/{roleId}")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    void delete(@PathVariable UUID tenantId, @PathVariable UUID roleId) {
        roles.deleteRole(roleId);
    }

    @GetMapping("/role-assignments")
    List<AssignmentView> assignments(@PathVariable UUID tenantId) {
        return roles.assignments();
    }

    @PostMapping("/role-assignments")
    @ResponseStatus(HttpStatus.CREATED)
    AssignmentView assign(@PathVariable UUID tenantId, @Valid @RequestBody AssignRoleRequest request) {
        return roles.assign(request.roleId(), request.userId(), request.groupId(), request.workspaceId());
    }

    @DeleteMapping("/role-assignments/{assignmentId}")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    void unassign(@PathVariable UUID tenantId, @PathVariable UUID assignmentId) {
        roles.unassign(assignmentId);
    }
}
