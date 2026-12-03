package com.studioautomation.platform.controlcenter.internal;

import java.time.OffsetDateTime;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import java.util.UUID;

import org.springframework.dao.DuplicateKeyException;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import tools.jackson.databind.JsonNode;

import com.studioautomation.platform.configuration.ConfigurationLookup;
import com.studioautomation.platform.controlcenter.internal.AutomationService.AutomationView;
import com.studioautomation.platform.controlcenter.internal.AutomationService.VersionView;
import com.studioautomation.platform.identity.AccessControl;
import com.studioautomation.platform.identity.CurrentUserProvider;
import com.studioautomation.platform.identity.Permission;
import com.studioautomation.platform.identity.RoleDirectory;
import com.studioautomation.platform.shared.audit.AuditPublisher;
import com.studioautomation.platform.shared.tenant.TenantContext;
import com.studioautomation.platform.shared.web.ApiException;
import com.studioautomation.platform.workflow.ActivityCatalog;
import com.studioautomation.platform.workflow.ActivityCatalog.ActivitySpec;
import com.studioautomation.platform.workflow.DataType;
import com.studioautomation.platform.workflow.DefinitionDiff;
import com.studioautomation.platform.workflow.ValidationIssue;
import com.studioautomation.platform.workflow.Values;
import com.studioautomation.platform.workflow.WorkflowCodec;
import com.studioautomation.platform.workflow.WorkflowCodec.InvalidDefinitionException;
import com.studioautomation.platform.workflow.WorkflowDefinition;
import com.studioautomation.platform.workflow.WorkflowEnvironment;
import com.studioautomation.platform.workflow.WorkflowInterpreter;
import com.studioautomation.platform.workflow.WorkflowInterpreter.Trace;
import com.studioautomation.platform.workflow.WorkflowValidator;

/**
 * The Studio's server side: one working draft per automation, validation, in-memory debug runs,
 * publishing immutable versions, comparison and export.
 *
 * <p>The backend is the source of truth: every definition the Studio sends is parsed into the
 * canonical {@link WorkflowDefinition}, validated here and stored in canonical form.
 */
@Service
public class StudioService {

    /** Identifies the working draft wherever a version id is accepted. */
    public static final String DRAFT = "draft";

    private final JdbcClient jdbc;
    private final AccessControl access;
    private final CurrentUserProvider currentUser;
    private final AuditPublisher audit;
    private final AutomationService automations;
    private final ConfigurationLookup configuration;
    private final RoleDirectory roles;
    private final ActivityCatalog catalog;
    private final WorkflowCodec codec;
    private final WorkflowValidator validator;
    private final WorkflowInterpreter interpreter;
    private final DefinitionDiff diff;

    StudioService(JdbcClient jdbc, AccessControl access, CurrentUserProvider currentUser, AuditPublisher audit,
                  AutomationService automations, ConfigurationLookup configuration, RoleDirectory roles,
                  ActivityCatalog catalog, WorkflowCodec codec, WorkflowValidator validator,
                  WorkflowInterpreter interpreter, DefinitionDiff diff) {
        this.jdbc = jdbc;
        this.access = access;
        this.currentUser = currentUser;
        this.audit = audit;
        this.automations = automations;
        this.configuration = configuration;
        this.roles = roles;
        this.catalog = catalog;
        this.codec = codec;
        this.validator = validator;
        this.interpreter = interpreter;
        this.diff = diff;
    }

    /**
     * @param saved            false when no draft has been saved yet and this is a starting point
     * @param basedOn          where an unsaved starting point came from: "starter" or "v&lt;n&gt;"
     * @param version          optimistic-lock version of the saved draft (null when not saved)
     * @param latestVersion    the newest version that has a definition, if any
     * @param latestVersionHash its definition hash, to show whether the draft has unpublished changes
     */
    public record DraftView(UUID automationId, boolean saved, String basedOn, JsonNode definition,
                            String definitionHash, Long version, OffsetDateTime updatedAt, String updatedByEmail,
                            Integer latestVersion, String latestVersionHash, List<ValidationIssue> issues) {
    }

    public record VersionDetail(VersionView version, JsonNode definition, List<ValidationIssue> issues) {
    }

    public record Catalog(String schemaVersion, List<ActivitySpec> activities, List<String> dataTypes,
                          Map<String, Object> limits) {
    }

    public record DebugRunRequest(JsonNode definition, String source, Map<String, Object> inputs, UUID environmentId,
                                  List<String> breakpoints, int skipBreakpointHits) {
    }

    public record DebugRunView(String definitionHash, Trace trace) {
    }

    public record Comparison(String from, String fromLabel, String to, String toLabel, DefinitionDiff.Result result) {
    }

    public record Export(String fileName, String json) {
    }

    private record Loaded(WorkflowDefinition definition, String label) {
    }

    public Catalog catalog() {
        return new Catalog(WorkflowDefinition.SCHEMA_VERSION, catalog.all(),
                java.util.Arrays.stream(DataType.values()).map(Enum::name).toList(),
                Map.of("maxNodes", WorkflowCodec.MAX_NODES, "maxBytes", WorkflowCodec.MAX_BYTES,
                        "maxParallelBranches", ActivityCatalog.MAX_PARALLEL_BRANCHES,
                        "maxSwitchCases", ActivityCatalog.MAX_SWITCH_CASES,
                        "debugMaxSteps", WorkflowInterpreter.Limits.DEBUG.maxSteps(),
                        "debugMaxMillis", WorkflowInterpreter.Limits.DEBUG.maxMillis()));
    }

    // -----------------------------------------------------------------------------------------
    // Draft
    // -----------------------------------------------------------------------------------------

    @Transactional(readOnly = true)
    public DraftView draft(UUID automationId) {
        automations.get(automationId);
        return draftView(automationId);
    }

    private DraftView draftView(UUID automationId) {
        Optional<LatestVersion> latest = latestWithDefinition(automationId);
        Optional<SavedDraft> saved = jdbc.sql("""
                        select d.definition::text as definition, d.definition_hash, d.version, d.updated_at,
                               u.email as updated_by_email
                          from workflow_draft d join app_user u on u.id = d.updated_by
                         where d.tenant_id = :t and d.automation_id = :a""")
                .param("t", TenantContext.require()).param("a", automationId)
                .query(SavedDraft.class).optional();
        Integer latestNumber = latest.map(LatestVersion::number).orElse(null);
        String latestHash = latest.map(LatestVersion::hash).orElse(null);
        if (saved.isPresent()) {
            SavedDraft row = saved.get();
            WorkflowDefinition definition = codec.read(row.definition());
            return new DraftView(automationId, true, null, codec.toTree(definition), row.definitionHash(),
                    row.version(), row.updatedAt(), row.updatedByEmail(), latestNumber, latestHash,
                    validate(definition));
        }
        WorkflowDefinition start = latest.filter(v -> !"RETIRED".equals(v.status()))
                .map(v -> codec.read(v.definition())).orElseGet(WorkflowDefinition::starter);
        String basedOn = latest.filter(v -> !"RETIRED".equals(v.status())).map(v -> "v" + v.number()).orElse("starter");
        return new DraftView(automationId, false, basedOn, codec.toTree(start), codec.hash(start), null, null, null,
                latestNumber, latestHash, validate(start));
    }

    /**
     * Saves the working draft. Drafts may be invalid (work in progress) but must be well-formed.
     *
     * @param version null to create the draft, otherwise the version being replaced
     */
    @Transactional
    public DraftView saveDraft(UUID automationId, JsonNode body, Long version) {
        AutomationView automation = automations.get(automationId);
        access.require(Permission.AUTOMATION_MANAGE, automation.workspaceId());
        if (!"ACTIVE".equals(automation.status())) {
            throw ApiException.conflict("The workflow of an archived automation cannot be changed.");
        }
        WorkflowDefinition definition = parse(body);
        String canonical = codec.canonical(definition);
        String hash = codec.hash(definition);
        UUID user = currentUser.get().id();
        if (version == null) {
            try {
                jdbc.sql("""
                                insert into workflow_draft (automation_id, tenant_id, schema_version, definition,
                                                            definition_hash, updated_by)
                                values (:a, :t, :s, cast(:d as jsonb), :h, :u)""")
                        .param("a", automationId).param("t", TenantContext.require())
                        .param("s", definition.schemaVersion()).param("d", canonical).param("h", hash)
                        .param("u", user).update();
            } catch (DuplicateKeyException e) {
                throw ApiException.staleVersion("The workflow draft");
            }
        } else {
            int updated = jdbc.sql("""
                            update workflow_draft set schema_version = :s, definition = cast(:d as jsonb),
                                   definition_hash = :h, updated_by = :u, updated_at = now(), version = version + 1
                             where automation_id = :a and version = :v""")
                    .param("s", definition.schemaVersion()).param("d", canonical).param("h", hash)
                    .param("u", user).param("a", automationId).param("v", version).update();
            if (updated == 0) {
                throw ApiException.staleVersion("The workflow draft");
            }
        }
        List<ValidationIssue> issues = validate(definition);
        Map<String, Object> details = new LinkedHashMap<>();
        details.put("definitionHash", hash);
        details.put("nodes", definition.nodes().size());
        details.put("errors", issues.stream().filter(ValidationIssue::isError).count());
        audit.record(currentUser.get().actor(), "WORKFLOW_DRAFT_SAVED", "automation", automationId, details);
        return draftView(automationId);
    }

    @Transactional(readOnly = true)
    public List<ValidationIssue> validate(UUID automationId, JsonNode body) {
        automations.get(automationId);
        return validate(parse(body));
    }

    // -----------------------------------------------------------------------------------------
    // Debug runs
    // -----------------------------------------------------------------------------------------

    /**
     * Runs a definition in memory and returns the step trace. Nothing is persisted except the
     * audit event; execution history and real runners arrive with the execution engine (Phase 3).
     */
    @Transactional
    public DebugRunView debugRun(UUID automationId, DebugRunRequest request) {
        AutomationView automation = automations.get(automationId);
        access.require(Permission.AUTOMATION_MANAGE, automation.workspaceId());
        WorkflowDefinition definition = request.definition() != null
                ? parse(request.definition())
                : load(automationId, request.source() == null ? DRAFT : request.source()).definition();
        if (!definition.parameters().isEmpty()) {
            // parameters read configuration values, which need their own permission
            access.require(Permission.CONFIG_READ);
        }
        if (request.environmentId() != null && !environmentExists(request.environmentId())) {
            throw ApiException.notFound("Environment");
        }
        TenantEnvironment environment = new TenantEnvironment();
        List<ValidationIssue> errors = validator.validate(definition, environment).errors();
        if (!errors.isEmpty()) {
            throw invalid("Fix the validation errors before running the workflow.", errors);
        }
        Set<String> breakpoints = request.breakpoints() == null ? Set.of() : Set.copyOf(request.breakpoints());
        Trace trace = interpreter.run(definition, request.inputs() == null ? Map.of() : request.inputs(), environment,
                new WorkflowInterpreter.Options(request.environmentId(), breakpoints,
                        Math.max(0, request.skipBreakpointHits()), WorkflowInterpreter.Limits.DEBUG));
        String hash = codec.hash(definition);
        Map<String, Object> details = new LinkedHashMap<>();
        details.put("definitionHash", hash);
        details.put("status", trace.status().name());
        details.put("steps", trace.steps().size());
        if (request.environmentId() != null) {
            details.put("environmentId", request.environmentId().toString());
        }
        if (trace.error() != null) {
            details.put("errorCode", trace.error().code());
        }
        audit.record(currentUser.get().actor(), "WORKFLOW_DEBUG_RUN", "automation", automationId, details);
        return new DebugRunView(hash, trace);
    }

    // -----------------------------------------------------------------------------------------
    // Versions
    // -----------------------------------------------------------------------------------------

    /** Publishes the saved draft as the next immutable version. */
    @Transactional
    public VersionView publish(UUID automationId, String changeNotes, long draftVersion) {
        AutomationView automation = automations.get(automationId);
        access.require(Permission.AUTOMATION_MANAGE, automation.workspaceId());
        if (!"ACTIVE".equals(automation.status())) {
            throw ApiException.conflict("Versions cannot be published for an archived automation.");
        }
        // Serialize publishing (and version numbering) per automation.
        jdbc.sql("select id from automation where id = :a for update").param("a", automationId).query(UUID.class).single();
        record Draft(String definition, long version) {
        }
        Draft draft = jdbc.sql("""
                        select definition::text as definition, version from workflow_draft
                         where tenant_id = :t and automation_id = :a for update""")
                .param("t", TenantContext.require()).param("a", automationId)
                .query(Draft.class).optional()
                .orElseThrow(() -> ApiException.conflict("Save the workflow before publishing it."));
        if (draft.version() != draftVersion) {
            throw ApiException.staleVersion("The workflow draft");
        }
        WorkflowDefinition definition = codec.read(draft.definition());
        List<ValidationIssue> errors = validator.validate(definition, new TenantEnvironment()).errors();
        if (!errors.isEmpty()) {
            throw invalid("The workflow has validation errors and cannot be published.", errors);
        }
        String hash = codec.hash(definition);
        Optional<LatestVersion> latest = latestWithDefinition(automationId);
        if (latest.isPresent() && latest.get().hash().equals(hash)) {
            throw ApiException.conflict("Nothing to publish: the draft is identical to version " + latest.get().number() + ".");
        }
        int next = jdbc.sql("select coalesce(max(version_number), 0) + 1 from automation_version where automation_id = :a")
                .param("a", automationId).query(Integer.class).single();
        UUID id = jdbc.sql("""
                        insert into automation_version (tenant_id, automation_id, version_number, status, change_notes,
                                                        schema_version, definition, definition_hash, created_by)
                        values (:t, :a, :n, 'PUBLISHED', :notes, :s, cast(:d as jsonb), :h, :by) returning id""")
                .param("t", TenantContext.require()).param("a", automationId).param("n", next)
                .param("notes", WorkspaceService.trim(changeNotes)).param("s", definition.schemaVersion())
                .param("d", codec.canonical(definition)).param("h", hash).param("by", currentUser.get().id())
                .query(UUID.class).single();
        audit.record(currentUser.get().actor(), "AUTOMATION_VERSION_PUBLISHED", "automation", automationId,
                Map.of("versionId", id.toString(), "versionNumber", next, "definitionHash", hash));
        return automations.findVersion(id);
    }

    @Transactional(readOnly = true)
    public VersionDetail version(UUID automationId, UUID versionId) {
        automations.get(automationId);
        VersionView version = automations.findVersion(versionId);
        if (!version.automationId().equals(automationId)) {
            throw ApiException.notFound("Automation version");
        }
        String text = definitionText(versionId);
        if (text == null) {
            return new VersionDetail(version, null, List.of());
        }
        WorkflowDefinition definition = codec.read(text);
        return new VersionDetail(version, codec.toTree(definition), validate(definition));
    }

    @Transactional(readOnly = true)
    public Comparison compare(UUID automationId, String from, String to) {
        automations.get(automationId);
        Loaded a = load(automationId, from);
        Loaded b = load(automationId, to);
        return new Comparison(from, a.label(), to, b.label(), diff.compare(a.definition(), b.definition()));
    }

    @Transactional(readOnly = true)
    public Export export(UUID automationId, String source) {
        AutomationView automation = automations.get(automationId);
        Loaded loaded = load(automationId, source);
        String slug = automation.name().toLowerCase().replaceAll("[^a-z0-9]+", "-").replaceAll("(^-|-$)", "");
        String suffix = DRAFT.equals(source) ? "draft" : loaded.label();
        return new Export((slug.isEmpty() ? "workflow" : slug) + "-" + suffix + ".workflow.json",
                codec.pretty(loaded.definition()));
    }

    // -----------------------------------------------------------------------------------------
    // Helpers
    // -----------------------------------------------------------------------------------------

    private List<ValidationIssue> validate(WorkflowDefinition definition) {
        return validator.validate(definition, new TenantEnvironment()).issues();
    }

    private WorkflowDefinition parse(JsonNode body) {
        if (body == null || body.isNull()) {
            throw ApiException.badRequest("A workflow definition is required.");
        }
        try {
            return codec.read(body);
        } catch (InvalidDefinitionException e) {
            throw new ApiException(HttpStatus.BAD_REQUEST, "invalid-definition", "Invalid workflow definition",
                    e.getMessage());
        }
    }

    private static ApiException invalid(String detail, List<ValidationIssue> errors) {
        return new ApiException(HttpStatus.UNPROCESSABLE_CONTENT, "workflow-invalid", "Workflow is not valid", detail)
                .with("issues", errors);
    }

    /** Loads the draft (saved, or its unsaved starting point) or a version of this automation. */
    private Loaded load(UUID automationId, String source) {
        if (source == null || DRAFT.equals(source)) {
            DraftView draft = draftView(automationId);
            return new Loaded(codec.read(draft.definition()), "draft");
        }
        UUID versionId;
        try {
            versionId = UUID.fromString(source);
        } catch (IllegalArgumentException e) {
            throw ApiException.badRequest("Expected 'draft' or a version id.");
        }
        VersionView version = automations.findVersion(versionId);
        if (!version.automationId().equals(automationId)) {
            throw ApiException.notFound("Automation version");
        }
        String text = definitionText(versionId);
        if (text == null) {
            throw ApiException.conflict("Version " + version.versionNumber() + " was registered before workflow"
                    + " definitions existed and has no workflow.");
        }
        return new Loaded(codec.read(text), "v" + version.versionNumber());
    }

    private String definitionText(UUID versionId) {
        return jdbc.sql("select definition::text from automation_version where id = :id").param("id", versionId)
                .query(String.class).optional().orElse(null);
    }

    private record SavedDraft(String definition, String definitionHash, long version, OffsetDateTime updatedAt,
                              String updatedByEmail) {
    }

    private record LatestVersion(int number, String status, String hash, String definition) {
    }

    private Optional<LatestVersion> latestWithDefinition(UUID automationId) {
        return jdbc.sql("""
                        select version_number as number, status, definition_hash as hash, definition::text as definition
                          from automation_version
                         where tenant_id = :t and automation_id = :a and definition is not null
                         order by version_number desc limit 1""")
                .param("t", TenantContext.require()).param("a", automationId)
                .query(LatestVersion.class).optional();
    }

    private boolean environmentExists(UUID environmentId) {
        return jdbc.sql("select exists (select 1 from environment where tenant_id = :t and id = :id)")
                .param("t", TenantContext.require()).param("id", environmentId).query(Boolean.class).single();
    }

    /** Tenant data for validation and debug runs, seen with the current user's permissions. */
    private final class TenantEnvironment implements WorkflowEnvironment {

        private final Map<String, Optional<SubWorkflow>> subWorkflows = new HashMap<>();

        @Override
        public Optional<SubWorkflow> subWorkflow(UUID automationId, int versionNumber) {
            return subWorkflows.computeIfAbsent(automationId + "@" + versionNumber, k -> findSubWorkflow(automationId,
                    versionNumber));
        }

        private Optional<SubWorkflow> findSubWorkflow(UUID automationId, int versionNumber) {
            record Row(UUID workspaceId, String name, String definition) {
            }
            return jdbc.sql("""
                            select a.workspace_id, a.name, v.definition::text as definition
                              from automation_version v join automation a on a.id = v.automation_id
                             where v.tenant_id = :t and v.automation_id = :a and v.version_number = :n
                               and v.status = 'PUBLISHED'""")
                    .param("t", TenantContext.require()).param("a", automationId).param("n", versionNumber)
                    .query(Row.class).optional()
                    .filter(row -> access.has(Permission.AUTOMATION_READ, row.workspaceId()))
                    .map(row -> new SubWorkflow(automationId, row.name(), versionNumber, codec.read(row.definition())));
        }

        @Override
        public boolean configurationKeyExists(String key) {
            return configuration.exists(key);
        }

        @Override
        public Optional<Object> configurationValue(String key, UUID environmentId) {
            return configuration.value(key, environmentId).map(Values::fromJson);
        }

        @Override
        public boolean roleExists(UUID roleId) {
            return roles.roleExists(roleId);
        }
    }
}
