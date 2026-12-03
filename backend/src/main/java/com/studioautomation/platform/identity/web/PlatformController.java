package com.studioautomation.platform.identity.web;

import java.util.List;
import java.util.UUID;

import jakarta.validation.Valid;
import jakarta.validation.constraints.Email;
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
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;

import com.studioautomation.platform.identity.internal.TenantAdministration;
import com.studioautomation.platform.identity.internal.TenantAdministration.OrganizationView;
import com.studioautomation.platform.identity.internal.TenantAdministration.TenantView;

/** Platform administration: organizations and tenants. Platform administrators only. */
@RestController
@RequestMapping("/api/v1/platform")
class PlatformController {

    static final String SLUG = "^[a-z0-9][a-z0-9-]{1,62}$";

    private final TenantAdministration administration;

    PlatformController(TenantAdministration administration) {
        this.administration = administration;
    }

    record CreateOrganizationRequest(@NotBlank @Size(max = 200) String name, @NotNull @Pattern(regexp = SLUG) String slug) {
    }

    record CreateTenantRequest(@NotNull UUID organizationId, @NotBlank @Size(max = 200) String name,
                               @NotNull @Pattern(regexp = SLUG) String slug,
                               @NotBlank @Email @Size(max = 254) String initialAdminEmail,
                               @NotBlank @Size(max = 200) String initialAdminDisplayName) {
    }

    record UpdateTenantStatusRequest(@NotNull @Pattern(regexp = "ACTIVE|SUSPENDED") String status, @NotNull Long version) {
    }

    @GetMapping("/organizations")
    List<OrganizationView> organizations() {
        return administration.organizations();
    }

    @PostMapping("/organizations")
    @ResponseStatus(HttpStatus.CREATED)
    OrganizationView createOrganization(@Valid @RequestBody CreateOrganizationRequest request) {
        return administration.createOrganization(request.name(), request.slug());
    }

    @GetMapping("/tenants")
    List<TenantView> tenants() {
        return administration.tenants();
    }

    @PostMapping("/tenants")
    @ResponseStatus(HttpStatus.CREATED)
    TenantView createTenant(@Valid @RequestBody CreateTenantRequest request) {
        return administration.createTenant(request.organizationId(), request.name(), request.slug(),
                request.initialAdminEmail(), request.initialAdminDisplayName());
    }

    @PatchMapping("/tenants/{tenantId}")
    TenantView updateTenantStatus(@PathVariable UUID tenantId, @Valid @RequestBody UpdateTenantStatusRequest request) {
        return administration.setTenantStatus(tenantId, request.status(), request.version());
    }
}
