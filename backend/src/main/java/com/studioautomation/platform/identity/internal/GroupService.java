package com.studioautomation.platform.identity.internal;

import java.time.OffsetDateTime;
import java.util.List;
import java.util.Map;
import java.util.UUID;

import org.springframework.dao.DuplicateKeyException;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import com.studioautomation.platform.identity.AccessControl;
import com.studioautomation.platform.identity.CurrentUserProvider;
import com.studioautomation.platform.identity.Permission;
import com.studioautomation.platform.shared.audit.AuditPublisher;
import com.studioautomation.platform.shared.tenant.TenantContext;
import com.studioautomation.platform.shared.web.ApiException;

/** User groups within the current tenant. Roles assigned to a group apply to all its members. */
@Service
public class GroupService {

    private final JdbcClient jdbc;
    private final AccessControl access;
    private final CurrentUserProvider currentUser;
    private final AuditPublisher audit;
    private final AdminGuard adminGuard;

    GroupService(JdbcClient jdbc, AccessControl access, CurrentUserProvider currentUser, AuditPublisher audit,
                 AdminGuard adminGuard) {
        this.jdbc = jdbc;
        this.access = access;
        this.currentUser = currentUser;
        this.audit = audit;
        this.adminGuard = adminGuard;
    }

    public record GroupView(UUID id, String name, String description, long memberCount, OffsetDateTime createdAt) {
    }

    public record GroupMemberView(UUID userId, String email, String displayName) {
    }

    @Transactional(readOnly = true)
    public List<GroupView> list() {
        access.require(Permission.USER_READ);
        return jdbc.sql("""
                        select g.id, g.name, g.description, g.created_at,
                               (select count(*) from group_member gm where gm.group_id = g.id) as member_count
                          from user_group g where g.tenant_id = :t order by g.name""")
                .param("t", TenantContext.require()).query(GroupView.class).list();
    }

    @Transactional
    public GroupView create(String name, String description) {
        access.require(Permission.USER_MANAGE);
        UUID id;
        try {
            id = jdbc.sql("insert into user_group (tenant_id, name, description) values (:t, :n, :d) returning id")
                    .param("t", TenantContext.require()).param("n", name.trim()).param("d", description == null ? "" : description.trim())
                    .query(UUID.class).single();
        } catch (DuplicateKeyException e) {
            throw ApiException.conflict("A group with this name already exists.");
        }
        audit.record(currentUser.get().actor(), "GROUP_CREATED", "group", id, Map.of("name", name.trim()));
        return get(id);
    }

    @Transactional
    public void delete(UUID groupId) {
        access.require(Permission.USER_MANAGE);
        GroupView group = get(groupId);
        adminGuard.ensureAdministratorRemains(AdminGuard.Change.removingGroup(groupId));
        jdbc.sql("delete from user_group where id = :id").param("id", groupId).update();
        audit.record(currentUser.get().actor(), "GROUP_DELETED", "group", groupId, Map.of("name", group.name()));
    }

    @Transactional(readOnly = true)
    public List<GroupMemberView> members(UUID groupId) {
        access.require(Permission.USER_READ);
        get(groupId);
        return jdbc.sql("""
                        select u.id as user_id, u.email, u.display_name
                          from group_member gm join app_user u on u.id = gm.user_id
                         where gm.group_id = :g order by u.display_name""")
                .param("g", groupId).query(GroupMemberView.class).list();
    }

    @Transactional
    public void addMember(UUID groupId, UUID userId) {
        access.require(Permission.USER_MANAGE);
        get(groupId);
        int inserted = jdbc.sql("""
                        insert into group_member (tenant_id, group_id, user_id) values (:t, :g, :u)
                        on conflict do nothing""")
                .param("t", TenantContext.require()).param("g", groupId).param("u", userId).update();
        if (inserted == 1) {
            audit.record(currentUser.get().actor(), "GROUP_MEMBER_ADDED", "group", groupId, Map.of("userId", userId.toString()));
        }
    }

    @Transactional
    public void removeMember(UUID groupId, UUID userId) {
        access.require(Permission.USER_MANAGE);
        get(groupId);
        adminGuard.ensureAdministratorRemains(AdminGuard.Change.removingGroupMember(groupId, userId));
        int deleted = jdbc.sql("delete from group_member where group_id = :g and user_id = :u")
                .param("g", groupId).param("u", userId).update();
        if (deleted == 0) {
            throw ApiException.notFound("Group member");
        }
        audit.record(currentUser.get().actor(), "GROUP_MEMBER_REMOVED", "group", groupId, Map.of("userId", userId.toString()));
    }

    private GroupView get(UUID groupId) {
        return jdbc.sql("""
                        select g.id, g.name, g.description, g.created_at,
                               (select count(*) from group_member gm where gm.group_id = g.id) as member_count
                          from user_group g where g.id = :id""")
                .param("id", groupId).query(GroupView.class).optional()
                .orElseThrow(() -> ApiException.notFound("Group"));
    }
}
