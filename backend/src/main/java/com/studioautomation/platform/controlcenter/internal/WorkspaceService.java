package com.studioautomation.platform.controlcenter.internal;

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
import com.studioautomation.platform.identity.WorkspaceScope;
import com.studioautomation.platform.shared.audit.AuditPublisher;
import com.studioautomation.platform.shared.tenant.TenantContext;
import com.studioautomation.platform.shared.web.ApiException;

/** Workspaces and the projects inside them. */
@Service
public class WorkspaceService {

    private final JdbcClient jdbc;
    private final AccessControl access;
    private final CurrentUserProvider currentUser;
    private final AuditPublisher audit;

    WorkspaceService(JdbcClient jdbc, AccessControl access, CurrentUserProvider currentUser, AuditPublisher audit) {
        this.jdbc = jdbc;
        this.access = access;
        this.currentUser = currentUser;
        this.audit = audit;
    }

    public record WorkspaceView(UUID id, String name, String description, String status, long projectCount,
                                long automationCount, OffsetDateTime createdAt, OffsetDateTime updatedAt, long version) {
    }

    public record ProjectView(UUID id, UUID workspaceId, String name, String description, String status,
                              long automationCount, OffsetDateTime createdAt, OffsetDateTime updatedAt, long version) {
    }

    private static final String SELECT_WORKSPACE = """
            select w.id, w.name, w.description, w.status, w.created_at, w.updated_at, w.version,
                   (select count(*) from project p where p.workspace_id = w.id) as project_count,
                   (select count(*) from automation a where a.workspace_id = w.id) as automation_count
              from workspace w where w.tenant_id = :t""";

    private static final String SELECT_PROJECT = """
            select p.id, p.workspace_id, p.name, p.description, p.status, p.created_at, p.updated_at, p.version,
                   (select count(*) from automation a where a.project_id = p.id) as automation_count
              from project p where p.tenant_id = :t""";

    @Transactional(readOnly = true)
    public List<WorkspaceView> list() {
        WorkspaceScope scope = access.scope(Permission.WORKSPACE_READ);
        if (scope.isEmpty()) {
            return List.of();
        }
        if (scope.allWorkspaces()) {
            return jdbc.sql(SELECT_WORKSPACE + " order by w.name").param("t", TenantContext.require())
                    .query(WorkspaceView.class).list();
        }
        return jdbc.sql(SELECT_WORKSPACE + " and w.id in (:ids) order by w.name")
                .param("t", TenantContext.require()).param("ids", scope.workspaceIds())
                .query(WorkspaceView.class).list();
    }

    @Transactional(readOnly = true)
    public WorkspaceView get(UUID id) {
        WorkspaceView workspace = find(id);
        access.require(Permission.WORKSPACE_READ, id);
        return workspace;
    }

    @Transactional
    public WorkspaceView create(String name, String description) {
        access.require(Permission.WORKSPACE_MANAGE);
        UUID id;
        try {
            id = jdbc.sql("insert into workspace (tenant_id, name, description, created_by) values (:t, :n, :d, :by) returning id")
                    .param("t", TenantContext.require()).param("n", name.trim()).param("d", trim(description))
                    .param("by", currentUser.get().id())
                    .query(UUID.class).single();
        } catch (DuplicateKeyException e) {
            throw ApiException.conflict("A workspace with this name already exists.");
        }
        audit.record(currentUser.get().actor(), "WORKSPACE_CREATED", "workspace", id, Map.of("name", name.trim()));
        return find(id);
    }

    @Transactional
    public WorkspaceView update(UUID id, String name, String description, String status, long version) {
        WorkspaceView before = find(id);
        access.require(Permission.WORKSPACE_MANAGE, id);
        int updated;
        try {
            updated = jdbc.sql("""
                            update workspace set name = :n, description = :d, status = :s, updated_at = now(), version = version + 1
                             where id = :id and version = :v""")
                    .param("n", name.trim()).param("d", trim(description)).param("s", status)
                    .param("id", id).param("v", version).update();
        } catch (DuplicateKeyException e) {
            throw ApiException.conflict("A workspace with this name already exists.");
        }
        if (updated == 0) {
            throw ApiException.staleVersion("Workspace");
        }
        Changes changes = new Changes().field("name", before.name(), name.trim())
                .field("description", before.description(), trim(description)).field("status", before.status(), status);
        audit.record(currentUser.get().actor(), statusAction("WORKSPACE", before.status(), status), "workspace", id, changes.asDetails());
        return find(id);
    }

    @Transactional(readOnly = true)
    public List<ProjectView> projects(UUID workspaceId) {
        find(workspaceId);
        access.require(Permission.PROJECT_READ, workspaceId);
        return jdbc.sql(SELECT_PROJECT + " and p.workspace_id = :w order by p.name")
                .param("t", TenantContext.require()).param("w", workspaceId)
                .query(ProjectView.class).list();
    }

    @Transactional
    public ProjectView createProject(UUID workspaceId, String name, String description) {
        WorkspaceView workspace = find(workspaceId);
        access.require(Permission.PROJECT_MANAGE, workspaceId);
        if (!"ACTIVE".equals(workspace.status())) {
            throw ApiException.conflict("Projects cannot be added to an archived workspace.");
        }
        UUID id;
        try {
            id = jdbc.sql("""
                            insert into project (tenant_id, workspace_id, name, description, created_by)
                            values (:t, :w, :n, :d, :by) returning id""")
                    .param("t", TenantContext.require()).param("w", workspaceId).param("n", name.trim())
                    .param("d", trim(description)).param("by", currentUser.get().id())
                    .query(UUID.class).single();
        } catch (DuplicateKeyException e) {
            throw ApiException.conflict("A project with this name already exists in the workspace.");
        }
        audit.record(currentUser.get().actor(), "PROJECT_CREATED", "project", id,
                Map.of("name", name.trim(), "workspaceId", workspaceId.toString()));
        return findProject(id);
    }

    @Transactional
    public ProjectView updateProject(UUID projectId, String name, String description, String status, long version) {
        ProjectView before = findProject(projectId);
        access.require(Permission.PROJECT_MANAGE, before.workspaceId());
        int updated;
        try {
            updated = jdbc.sql("""
                            update project set name = :n, description = :d, status = :s, updated_at = now(), version = version + 1
                             where id = :id and version = :v""")
                    .param("n", name.trim()).param("d", trim(description)).param("s", status)
                    .param("id", projectId).param("v", version).update();
        } catch (DuplicateKeyException e) {
            throw ApiException.conflict("A project with this name already exists in the workspace.");
        }
        if (updated == 0) {
            throw ApiException.staleVersion("Project");
        }
        Changes changes = new Changes().field("name", before.name(), name.trim())
                .field("description", before.description(), trim(description)).field("status", before.status(), status);
        audit.record(currentUser.get().actor(), statusAction("PROJECT", before.status(), status), "project", projectId, changes.asDetails());
        return findProject(projectId);
    }

    @Transactional(readOnly = true)
    public ProjectView getProject(UUID projectId) {
        ProjectView project = findProject(projectId);
        access.require(Permission.PROJECT_READ, project.workspaceId());
        return project;
    }

    WorkspaceView find(UUID id) {
        return jdbc.sql(SELECT_WORKSPACE + " and w.id = :id").param("t", TenantContext.require()).param("id", id)
                .query(WorkspaceView.class).optional()
                .orElseThrow(() -> ApiException.notFound("Workspace"));
    }

    ProjectView findProject(UUID id) {
        return jdbc.sql(SELECT_PROJECT + " and p.id = :id").param("t", TenantContext.require()).param("id", id)
                .query(ProjectView.class).optional()
                .orElseThrow(() -> ApiException.notFound("Project"));
    }

    static String statusAction(String resource, String before, String after) {
        if (!before.equals(after)) {
            return resource + ("ARCHIVED".equals(after) ? "_ARCHIVED" : "_RESTORED");
        }
        return resource + "_UPDATED";
    }

    static String trim(String value) {
        return value == null ? "" : value.trim();
    }
}
