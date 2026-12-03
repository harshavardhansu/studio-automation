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
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PatchMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;

import com.studioautomation.platform.identity.internal.GroupService;
import com.studioautomation.platform.identity.internal.GroupService.GroupMemberView;
import com.studioautomation.platform.identity.internal.GroupService.GroupView;
import com.studioautomation.platform.identity.internal.MemberService;
import com.studioautomation.platform.identity.internal.MemberService.MemberView;
import com.studioautomation.platform.shared.web.PageResponse;

/** Tenant members and groups. */
@RestController
@RequestMapping("/api/v1/tenants/{tenantId}")
class MemberController {

    private final MemberService members;
    private final GroupService groups;

    MemberController(MemberService members, GroupService groups) {
        this.members = members;
        this.groups = groups;
    }

    record AddMemberRequest(@NotBlank @Email @Size(max = 254) String email, @NotBlank @Size(max = 200) String displayName) {
    }

    record UpdateMemberRequest(@NotNull @Pattern(regexp = "ACTIVE|DISABLED") String status) {
    }

    record CreateGroupRequest(@NotBlank @Size(max = 100) String name, @Size(max = 500) String description) {
    }

    @GetMapping("/members")
    PageResponse<MemberView> list(@PathVariable UUID tenantId, @RequestParam(required = false) String q,
                                  @RequestParam(defaultValue = "0") int page, @RequestParam(defaultValue = "50") int size) {
        return members.list(q, page, size);
    }

    @PostMapping("/members")
    @ResponseStatus(HttpStatus.CREATED)
    MemberView add(@PathVariable UUID tenantId, @Valid @RequestBody AddMemberRequest request) {
        return members.add(request.email(), request.displayName());
    }

    @PatchMapping("/members/{userId}")
    MemberView update(@PathVariable UUID tenantId, @PathVariable UUID userId, @Valid @RequestBody UpdateMemberRequest request) {
        return members.setStatus(userId, request.status());
    }

    @GetMapping("/groups")
    List<GroupView> groups(@PathVariable UUID tenantId) {
        return groups.list();
    }

    @PostMapping("/groups")
    @ResponseStatus(HttpStatus.CREATED)
    GroupView createGroup(@PathVariable UUID tenantId, @Valid @RequestBody CreateGroupRequest request) {
        return groups.create(request.name(), request.description());
    }

    @DeleteMapping("/groups/{groupId}")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    void deleteGroup(@PathVariable UUID tenantId, @PathVariable UUID groupId) {
        groups.delete(groupId);
    }

    @GetMapping("/groups/{groupId}/members")
    List<GroupMemberView> groupMembers(@PathVariable UUID tenantId, @PathVariable UUID groupId) {
        return groups.members(groupId);
    }

    @PutMapping("/groups/{groupId}/members/{userId}")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    void addGroupMember(@PathVariable UUID tenantId, @PathVariable UUID groupId, @PathVariable UUID userId) {
        groups.addMember(groupId, userId);
    }

    @DeleteMapping("/groups/{groupId}/members/{userId}")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    void removeGroupMember(@PathVariable UUID tenantId, @PathVariable UUID groupId, @PathVariable UUID userId) {
        groups.removeMember(groupId, userId);
    }
}
