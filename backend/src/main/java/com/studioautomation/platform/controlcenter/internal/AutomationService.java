package com.studioautomation.platform.controlcenter.internal;

import java.sql.ResultSet;
import java.sql.SQLException;
import java.time.OffsetDateTime;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;

import org.springframework.dao.DuplicateKeyException;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import com.studioautomation.platform.controlcenter.internal.WorkspaceService.ProjectView;
import com.studioautomation.platform.identity.AccessControl;
import com.studioautomation.platform.identity.CurrentUserProvider;
import com.studioautomation.platform.identity.Permission;
import com.studioautomation.platform.identity.WorkspaceScope;
import com.studioautomation.platform.shared.audit.AuditPublisher;
import com.studioautomation.platform.shared.tenant.TenantContext;
import com.studioautomation.platform.shared.web.ApiException;
import com.studioautomation.platform.shared.web.PageResponse;

/**
 * Automation inventory and version registry.
 *
 * <p>In Phase 1 a version is a registry record (number, notes, status). Workflow definitions and
 * publishing arrive in Phase 2; until then a version can only be DRAFT or RETIRED.
 */
@Service
public class AutomationService {

    private final JdbcClient jdbc;
    private final AccessControl access;
    private final CurrentUserProvider currentUser;
    private final AuditPublisher audit;
    private final WorkspaceService workspaces;

    AutomationService(JdbcClient jdbc, AccessControl access, CurrentUserProvider currentUser, AuditPublisher audit,
                      WorkspaceService workspaces) {
        this.jdbc = jdbc;
        this.access = access;
        this.currentUser = currentUser;
        this.audit = audit;
        this.workspaces = workspaces;
    }

    public record AutomationView(UUID id, UUID workspaceId, String workspaceName, UUID projectId, String projectName,
                                 String name, String description, String businessProcess, String criticality,
                                 UUID ownerUserId, String ownerEmail, List<String> tags, String status,
                                 Integer latestVersion, OffsetDateTime createdAt, OffsetDateTime updatedAt, long version) {
    }

    public record VersionView(UUID id, UUID automationId, int versionNumber, String status, String changeNotes,
                              UUID createdBy, String createdByEmail, OffsetDateTime createdAt, OffsetDateTime updatedAt) {
    }

    public record AutomationInput(String name, String description, String businessProcess, String criticality,
                                  UUID ownerUserId, List<String> tags) {
    }

    private static final String SELECT = """
            select a.id, a.workspace_id, w.name as workspace_name, a.project_id, p.name as project_name, a.name,
                   a.description, a.business_process, a.criticality, a.owner_user_id, u.email as owner_email, a.tags,
                   a.status, a.created_at, a.updated_at, a.version,
                   (select max(v.version_number) from automation_version v where v.automation_id = a.id) as latest_version
              from automation a
              join workspace w on w.id = a.workspace_id
              join project p on p.id = a.project_id
              left join app_user u on u.id = a.owner_user_id
             where a.tenant_id = :t""";

    @Transactional(readOnly = true)
    public PageResponse<AutomationView> search(UUID workspaceId, UUID projectId, String query, String status,
                                               int page, int size) {
        WorkspaceScope scope = access.scope(Permission.AUTOMATION_READ);
        int safeSize = PageResponse.safeSize(size);
        int safePage = PageResponse.safePage(page);
        if (scope.isEmpty() || (workspaceId != null && !scope.includes(workspaceId))) {
            return new PageResponse<>(List.of(), safePage, safeSize, 0);
        }
        StringBuilder where = new StringBuilder();
        Map<String, Object> params = new LinkedHashMap<>();
        params.put("t", TenantContext.require());
        if (!scope.allWorkspaces()) {
            where.append(" and a.workspace_id in (:scope)");
            params.put("scope", scope.workspaceIds());
        }
        if (workspaceId != null) {
            where.append(" and a.workspace_id = :w");
            params.put("w", workspaceId);
        }
        if (projectId != null) {
            where.append(" and a.project_id = :p");
            params.put("p", projectId);
        }
        if (status != null && !status.isBlank()) {
            where.append(" and a.status = :status");
            params.put("status", status);
        }
        if (query != null && !query.isBlank()) {
            where.append(" and (lower(a.name) like :q or lower(a.description) like :q or lower(a.business_process) like :q"
                    + " or exists (select 1 from unnest(a.tags) tag where lower(tag) like :q))");
            params.put("q", "%" + query.trim().toLowerCase() + "%");
        }
        var count = jdbc.sql("select count(*) from automation a where a.tenant_id = :t" + where).params(params);
        long total = count.query(Long.class).single();
        Map<String, Object> pageParams = new LinkedHashMap<>(params);
        pageParams.put("limit", safeSize);
        pageParams.put("offset", (long) safePage * safeSize);
        List<AutomationView> items = jdbc.sql(SELECT + where + " order by a.updated_at desc limit :limit offset :offset")
                .params(pageParams).query(AutomationService::map).list();
        return new PageResponse<>(items, safePage, safeSize, total);
    }

    @Transactional(readOnly = true)
    public AutomationView get(UUID id) {
        AutomationView automation = find(id);
        access.require(Permission.AUTOMATION_READ, automation.workspaceId());
        return automation;
    }

    @Transactional
    public AutomationView create(UUID projectId, AutomationInput input) {
        ProjectView project = workspaces.findProject(projectId);
        access.require(Permission.AUTOMATION_MANAGE, project.workspaceId());
        if (!"ACTIVE".equals(project.status())) {
            throw ApiException.conflict("Automations cannot be added to an archived project.");
        }
        UUID id;
        try {
            id = jdbc.sql("""
                            insert into automation (tenant_id, workspace_id, project_id, name, description, business_process,
                                                    criticality, owner_user_id, tags, created_by)
                            values (:t, :w, :p, :n, :d, :bp, :c, :owner, :tags, :by) returning id""")
                    .param("t", TenantContext.require()).param("w", project.workspaceId()).param("p", projectId)
                    .param("n", input.name().trim()).param("d", WorkspaceService.trim(input.description()))
                    .param("bp", WorkspaceService.trim(input.businessProcess())).param("c", input.criticality())
                    .param("owner", input.ownerUserId()).param("tags", normalizeTags(input.tags()))
                    .param("by", currentUser.get().id())
                    .query(UUID.class).single();
        } catch (DuplicateKeyException e) {
            throw ApiException.conflict("An automation with this name already exists in the project.");
        }
        audit.record(currentUser.get().actor(), "AUTOMATION_CREATED", "automation", id,
                Map.of("name", input.name().trim(), "projectId", projectId.toString(), "criticality", input.criticality()));
        return find(id);
    }

    @Transactional
    public AutomationView update(UUID id, AutomationInput input, String status, long version) {
        AutomationView before = find(id);
        access.require(Permission.AUTOMATION_MANAGE, before.workspaceId());
        String[] tags = normalizeTags(input.tags());
        int updated;
        try {
            updated = jdbc.sql("""
                            update automation set name = :n, description = :d, business_process = :bp, criticality = :c,
                                   owner_user_id = :owner, tags = :tags, status = :s, updated_at = now(), version = version + 1
                             where id = :id and version = :v""")
                    .param("n", input.name().trim()).param("d", WorkspaceService.trim(input.description()))
                    .param("bp", WorkspaceService.trim(input.businessProcess())).param("c", input.criticality())
                    .param("owner", input.ownerUserId()).param("tags", tags).param("s", status)
                    .param("id", id).param("v", version).update();
        } catch (DuplicateKeyException e) {
            throw ApiException.conflict("An automation with this name already exists in the project.");
        }
        if (updated == 0) {
            throw ApiException.staleVersion("Automation");
        }
        Changes changes = new Changes()
                .field("name", before.name(), input.name().trim())
                .field("description", before.description(), WorkspaceService.trim(input.description()))
                .field("businessProcess", before.businessProcess(), WorkspaceService.trim(input.businessProcess()))
                .field("criticality", before.criticality(), input.criticality())
                .field("ownerUserId", str(before.ownerUserId()), str(input.ownerUserId()))
                .field("tags", before.tags(), Arrays.asList(tags))
                .field("status", before.status(), status);
        audit.record(currentUser.get().actor(), WorkspaceService.statusAction("AUTOMATION", before.status(), status),
                "automation", id, changes.asDetails());
        return find(id);
    }

    private static final String SELECT_VERSION = """
            select v.id, v.automation_id, v.version_number, v.status, v.change_notes, v.created_by,
                   u.email as created_by_email, v.created_at, v.updated_at
              from automation_version v join app_user u on u.id = v.created_by
             where v.tenant_id = :t""";

    @Transactional(readOnly = true)
    public List<VersionView> versions(UUID automationId) {
        get(automationId);
        return jdbc.sql(SELECT_VERSION + " and v.automation_id = :a order by v.version_number desc")
                .param("t", TenantContext.require()).param("a", automationId)
                .query(VersionView.class).list();
    }

    @Transactional
    public VersionView createVersion(UUID automationId, String changeNotes) {
        AutomationView automation = find(automationId);
        access.require(Permission.AUTOMATION_MANAGE, automation.workspaceId());
        if (!"ACTIVE".equals(automation.status())) {
            throw ApiException.conflict("Versions cannot be registered for an archived automation.");
        }
        // Serialize version numbering per automation.
        jdbc.sql("select id from automation where id = :a for update").param("a", automationId).query(UUID.class).single();
        int next = jdbc.sql("select coalesce(max(version_number), 0) + 1 from automation_version where automation_id = :a")
                .param("a", automationId).query(Integer.class).single();
        UUID id = jdbc.sql("""
                        insert into automation_version (tenant_id, automation_id, version_number, change_notes, created_by)
                        values (:t, :a, :n, :notes, :by) returning id""")
                .param("t", TenantContext.require()).param("a", automationId).param("n", next)
                .param("notes", WorkspaceService.trim(changeNotes)).param("by", currentUser.get().id())
                .query(UUID.class).single();
        audit.record(currentUser.get().actor(), "AUTOMATION_VERSION_REGISTERED", "automation", automationId,
                Map.of("versionId", id.toString(), "versionNumber", next));
        return findVersion(id);
    }

    @Transactional
    public VersionView retireVersion(UUID automationId, UUID versionId) {
        AutomationView automation = find(automationId);
        access.require(Permission.AUTOMATION_MANAGE, automation.workspaceId());
        VersionView version = findVersion(versionId);
        if (!version.automationId().equals(automationId)) {
            throw ApiException.notFound("Automation version");
        }
        if ("RETIRED".equals(version.status())) {
            throw ApiException.conflict("This version is already retired.");
        }
        jdbc.sql("update automation_version set status = 'RETIRED', updated_at = now() where id = :id")
                .param("id", versionId).update();
        audit.record(currentUser.get().actor(), "AUTOMATION_VERSION_RETIRED", "automation", automationId,
                Map.of("versionId", versionId.toString(), "versionNumber", version.versionNumber()));
        return findVersion(versionId);
    }

    private AutomationView find(UUID id) {
        return jdbc.sql(SELECT + " and a.id = :id").param("t", TenantContext.require()).param("id", id)
                .query(AutomationService::map).optional()
                .orElseThrow(() -> ApiException.notFound("Automation"));
    }

    private VersionView findVersion(UUID id) {
        return jdbc.sql(SELECT_VERSION + " and v.id = :id").param("t", TenantContext.require()).param("id", id)
                .query(VersionView.class).optional()
                .orElseThrow(() -> ApiException.notFound("Automation version"));
    }

    private static String[] normalizeTags(List<String> tags) {
        List<String> normalized = new ArrayList<>();
        for (String tag : tags == null ? List.<String>of() : tags) {
            String t = tag == null ? "" : tag.trim().toLowerCase();
            if (!t.isEmpty() && !normalized.contains(t)) {
                if (t.length() > 50) {
                    throw ApiException.badRequest("Tags may be at most 50 characters long.");
                }
                normalized.add(t);
            }
        }
        if (normalized.size() > 20) {
            throw ApiException.badRequest("An automation may have at most 20 tags.");
        }
        return normalized.toArray(String[]::new);
    }

    private static String str(UUID id) {
        return id == null ? null : id.toString();
    }

    private static AutomationView map(ResultSet rs, int n) throws SQLException {
        int latest = rs.getInt("latest_version");
        Integer latestVersion = rs.wasNull() ? null : latest;
        return new AutomationView(
                rs.getObject("id", UUID.class), rs.getObject("workspace_id", UUID.class), rs.getString("workspace_name"),
                rs.getObject("project_id", UUID.class), rs.getString("project_name"), rs.getString("name"),
                rs.getString("description"), rs.getString("business_process"), rs.getString("criticality"),
                rs.getObject("owner_user_id", UUID.class), rs.getString("owner_email"),
                Arrays.asList((String[]) rs.getArray("tags").getArray()), rs.getString("status"),
                latestVersion,
                rs.getObject("created_at", OffsetDateTime.class), rs.getObject("updated_at", OffsetDateTime.class),
                rs.getLong("version"));
    }
}
