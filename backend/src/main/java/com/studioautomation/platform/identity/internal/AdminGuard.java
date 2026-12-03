package com.studioautomation.platform.identity.internal;

import java.util.UUID;

import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Component;

import com.studioautomation.platform.shared.tenant.TenantContext;
import com.studioautomation.platform.shared.web.ApiException;

/**
 * Prevents a tenant from being locked out: every change that could remove administrator rights
 * is rejected if no other active, tenant-wide Tenant Administrator would remain.
 */
@Component
class AdminGuard {

    static final UUID TENANT_ADMIN_ROLE = UUID.fromString("00000000-0000-7000-8000-000000000001");

    private final JdbcClient jdbc;

    AdminGuard(JdbcClient jdbc) {
        this.jdbc = jdbc;
    }

    /** Describes the change being made; null fields are ignored. */
    record Change(UUID disabledUser, UUID removedAssignment, UUID removedGroup, UUID groupMemberGroup, UUID groupMemberUser) {
        static Change disablingUser(UUID userId) {
            return new Change(userId, null, null, null, null);
        }

        static Change removingAssignment(UUID assignmentId) {
            return new Change(null, assignmentId, null, null, null);
        }

        static Change removingGroup(UUID groupId) {
            return new Change(null, null, groupId, null, null);
        }

        static Change removingGroupMember(UUID groupId, UUID userId) {
            return new Change(null, null, null, groupId, userId);
        }
    }

    void ensureAdministratorRemains(Change change) {
        long remaining = jdbc.sql("""
                        select count(distinct m.user_id)
                          from tenant_membership m
                          join app_user u on u.id = m.user_id
                         where m.tenant_id = :tenantId
                           and m.status = 'ACTIVE' and u.status <> 'DISABLED'
                           and m.user_id is distinct from cast(:disabledUser as uuid)
                           and exists (
                               select 1 from role_assignment ra
                                where ra.tenant_id = :tenantId and ra.role_id = :adminRole and ra.workspace_id is null
                                  and ra.id is distinct from cast(:removedAssignment as uuid)
                                  and (ra.user_id = m.user_id
                                       or (ra.group_id is distinct from cast(:removedGroup as uuid)
                                           and exists (select 1 from group_member gm
                                                        where gm.tenant_id = :tenantId and gm.group_id = ra.group_id
                                                          and gm.user_id = m.user_id
                                                          and (gm.group_id, gm.user_id) is distinct from
                                                              (cast(:gmGroup as uuid), cast(:gmUser as uuid))))))""")
                .param("tenantId", TenantContext.require())
                .param("adminRole", TENANT_ADMIN_ROLE)
                .param("disabledUser", change.disabledUser())
                .param("removedAssignment", change.removedAssignment())
                .param("removedGroup", change.removedGroup())
                .param("gmGroup", change.groupMemberGroup())
                .param("gmUser", change.groupMemberUser())
                .query(Long.class).single();
        if (remaining == 0) {
            throw ApiException.conflict("This change would leave the tenant without an active Tenant Administrator.");
        }
    }
}
