package com.studioautomation.platform.orchestration.internal;

import java.time.OffsetDateTime;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Deque;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import java.util.UUID;

import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Component;
import org.springframework.transaction.annotation.Propagation;
import org.springframework.transaction.annotation.Transactional;

import com.studioautomation.platform.configuration.ConfigurationLookup;
import com.studioautomation.platform.controlcenter.AutomationDirectory;
import com.studioautomation.platform.controlcenter.AutomationDirectory.AutomationRef;
import com.studioautomation.platform.controlcenter.AutomationDirectory.WorkflowVersion;
import com.studioautomation.platform.identity.MemberDirectory;
import com.studioautomation.platform.identity.Permission;
import com.studioautomation.platform.identity.RoleDirectory;
import com.studioautomation.platform.orchestration.ExecutionStatus;
import com.studioautomation.platform.orchestration.internal.EngineTasks.Kind;
import com.studioautomation.platform.shared.audit.AuditPublisher;
import com.studioautomation.platform.shared.audit.AuditPublisher.Actor;
import com.studioautomation.platform.shared.tenant.TenantContext;
import com.studioautomation.platform.workflow.ActivityCatalog;
import com.studioautomation.platform.workflow.ValidationIssue;
import com.studioautomation.platform.workflow.Values;
import com.studioautomation.platform.workflow.WorkflowCodec;
import com.studioautomation.platform.workflow.WorkflowDefinition;
import com.studioautomation.platform.workflow.WorkflowEnvironment.SubWorkflow;
import com.studioautomation.platform.workflow.WorkflowInterpreter;
import com.studioautomation.platform.workflow.WorkflowValidator;

/**
 * Creates executions for every trigger type and takes them through CREATED and VALIDATING to
 * QUEUED (or FAILED, with the reasons). Callers authorize the request first; this class checks
 * that the execution may run: the published definition is intact, valid and executable, the inputs
 * are acceptable, and the member it runs as may run it.
 */
@Component
class ExecutionFactory {

    enum TriggerType { MANUAL, RERUN, SCHEDULE, QUEUE, AUTOMATION_COMPLETED }

    /**
     * @param triggerKey unique per tenant; a second request with the same key returns the first execution
     * @param runAsUserId the member whose authority the execution runs with
     */
    record Request(UUID automationId, int versionNumber, UUID environmentId, Map<String, Object> inputs, int priority,
                   TriggerType triggerType, UUID triggerId, String triggerKey, UUID workItemId, UUID rerunOf,
                   int chainDepth, UUID runAsUserId, UUID createdBy, Actor actor) {
    }

    /** @param created false when an execution with the same trigger key already existed */
    record Created(ExecutionRow execution, boolean created) {
    }

    private final JdbcClient jdbc;
    private final ExecutionLifecycle lifecycle;
    private final EngineTasks tasks;
    private final AutomationDirectory directory;
    private final ConfigurationLookup configuration;
    private final RoleDirectory roles;
    private final MemberDirectory members;
    private final ActivityCatalog catalog;
    private final WorkflowCodec codec;
    private final WorkflowValidator validator;
    private final WorkflowInterpreter interpreter;
    private final AuditPublisher audit;
    private final Json json;

    ExecutionFactory(JdbcClient jdbc, ExecutionLifecycle lifecycle, EngineTasks tasks, AutomationDirectory directory,
                     ConfigurationLookup configuration, RoleDirectory roles, MemberDirectory members,
                     ActivityCatalog catalog, WorkflowCodec codec, WorkflowValidator validator,
                     WorkflowInterpreter interpreter, AuditPublisher audit, Json json) {
        this.jdbc = jdbc;
        this.lifecycle = lifecycle;
        this.tasks = tasks;
        this.directory = directory;
        this.configuration = configuration;
        this.roles = roles;
        this.members = members;
        this.catalog = catalog;
        this.codec = codec;
        this.validator = validator;
        this.interpreter = interpreter;
        this.audit = audit;
        this.json = json;
    }

    EngineEnvironment environment(Map<String, Object> snapshot) {
        return new EngineEnvironment(snapshot, directory, configuration, roles, codec);
    }

    @Transactional(propagation = Propagation.MANDATORY)
    Created create(Request request) {
        AutomationRef automation = directory.automation(request.automationId())
                .orElseThrow(() -> new IllegalArgumentException("Unknown automation " + request.automationId()));
        WorkflowVersion version = directory.version(request.automationId(), request.versionNumber())
                .orElseThrow(() -> new IllegalArgumentException("Automation " + request.automationId()
                        + " has no version " + request.versionNumber() + " with a workflow"));
        OffsetDateTime now = lifecycle.now();
        String inputs = json.write(Values.normalize(request.inputs() == null ? Map.of() : request.inputs()));
        Optional<UUID> inserted = jdbc.sql("""
                        insert into execution (tenant_id, workspace_id, automation_id, automation_version_id, version_number,
                                               definition_hash, environment_id, status, trigger_type, trigger_id,
                                               trigger_key, work_item_id, rerun_of, chain_depth, priority, inputs,
                                               run_as_user_id, created_by, created_at, updated_at)
                        values (:t, :ws, :a, :v, :n, :h, :env, 'CREATED', :tt, :tid, :tkey, :wi, :rerun, :depth, :p,
                                cast(:in as jsonb), :runAs, :by, :now, :now)
                        on conflict (tenant_id, trigger_key) do nothing
                        returning id""")
                .param("t", TenantContext.require()).param("ws", automation.workspaceId()).param("a", automation.id())
                .param("v", version.id()).param("n", version.versionNumber()).param("h", version.definitionHash())
                .param("env", request.environmentId()).param("tt", request.triggerType().name())
                .param("tid", request.triggerId()).param("tkey", request.triggerKey()).param("wi", request.workItemId())
                .param("rerun", request.rerunOf()).param("depth", request.chainDepth())
                .param("p", Math.clamp(request.priority(), 0, 100)).param("in", inputs)
                .param("runAs", request.runAsUserId()).param("by", request.createdBy()).param("now", now)
                .query(UUID.class).optional();
        if (inserted.isEmpty()) {
            UUID existing = jdbc.sql("select id from execution where tenant_id = :t and trigger_key = :k")
                    .param("t", TenantContext.require()).param("k", request.triggerKey()).query(UUID.class).single();
            return new Created(lifecycle.find(existing).orElseThrow(), false);
        }
        ExecutionRow e = lifecycle.find(inserted.get()).orElseThrow();
        lifecycle.note(e, "Created (" + request.triggerType().name().toLowerCase().replace('_', ' ') + ")", request.actor());
        Map<String, Object> details = new LinkedHashMap<>();
        details.put("automationId", automation.id().toString());
        details.put("versionNumber", version.versionNumber());
        details.put("triggerType", request.triggerType().name());
        if (request.triggerId() != null) {
            details.put("triggerId", request.triggerId().toString());
        }
        if (request.workItemId() != null) {
            details.put("workItemId", request.workItemId().toString());
        }
        audit.record(request.actor(), "EXECUTION_CREATED", "execution", e.id(), details);

        e = lifecycle.transition(e, ExecutionStatus.VALIDATING, "Checking the version, inputs and permissions",
                ExecutionLifecycle.ENGINE);
        EngineEnvironment environment = environment(Map.of());
        List<String> problems = validate(e, automation, version, environment);
        if (environment.changed()) {
            jdbc.sql("update execution set snapshot = cast(:s as jsonb) where id = :id")
                    .param("s", json.write(environment.snapshot())).param("id", e.id()).update();
        }
        if (!problems.isEmpty()) {
            Map<String, Object> error = ExecutionLifecycle.error("ValidationFailed", problems.getFirst(), null);
            error.put("problems", problems);
            return new Created(lifecycle.finish(e, ExecutionStatus.FAILED, null, error, "Validation failed: "
                    + problems.getFirst(), ExecutionLifecycle.ENGINE), true);
        }
        e = lifecycle.transition(e, ExecutionStatus.QUEUED, "Ready to run", ExecutionLifecycle.ENGINE);
        tasks.requestBy(Kind.ADVANCE, e.tenantId(), e.id(), lifecycle.now(), e.priority());
        return new Created(e, true);
    }

    private List<String> validate(ExecutionRow e, AutomationRef automation, WorkflowVersion version,
                                  EngineEnvironment environment) {
        List<String> problems = new ArrayList<>();
        if (!"ACTIVE".equals(automation.status())) {
            problems.add("The automation is archived.");
        }
        if (!"PUBLISHED".equals(version.status())) {
            problems.add("Version " + version.versionNumber() + " is retired and cannot be run.");
        }
        if (e.environmentId() != null) {
            Optional<String> status = directory.environmentStatus(e.environmentId());
            if (status.isEmpty()) {
                problems.add("The environment does not exist.");
            } else if (!"ACTIVE".equals(status.get())) {
                problems.add("The environment is archived.");
            }
        }
        if (e.runAsUserId() == null || !members.has(e.runAsUserId(), Permission.EXECUTION_RUN, automation.workspaceId())) {
            problems.add("The member this execution runs as is not allowed to run this automation (execution:run).");
        }
        WorkflowDefinition definition = codec.read(version.definition());
        if (!codec.hash(definition).equals(version.definitionHash())) {
            problems.add("The stored definition of version " + version.versionNumber()
                    + " does not match its hash; it may have been altered.");
            return problems;
        }
        List<ValidationIssue> errors = validator.validate(definition, environment).errors();
        errors.stream().limit(5).forEach(i -> problems.add("Validation: " + i.message()));
        if (!errors.isEmpty()) {
            return problems;
        }
        notExecutable(definition, environment).forEach(problems::add);
        List<UUID> runnerRoles = definition.permissions().runnerRoleIds();
        if (!runnerRoles.isEmpty() && e.runAsUserId() != null && runnerRoles.stream()
                .noneMatch(r -> members.holdsRole(e.runAsUserId(), r, automation.workspaceId()))) {
            problems.add("The workflow may only be run by members of its runner roles.");
        }
        if (problems.isEmpty()) {
            interpreter.checkInputs(definition, json.map(e.inputs()), environment, e.environmentId())
                    .ifPresent(f -> problems.add(f.message()));
        }
        return problems;
    }

    /** Activities whose runtime belongs to a later phase, in the workflow and every sub-workflow it calls. */
    private List<String> notExecutable(WorkflowDefinition root, EngineEnvironment environment) {
        List<String> problems = new ArrayList<>();
        Deque<WorkflowDefinition> pending = new ArrayDeque<>(List.of(root));
        Set<String> seen = new HashSet<>();
        while (!pending.isEmpty()) {
            WorkflowDefinition definition = pending.pop();
            for (WorkflowDefinition.Node node : definition.nodes()) {
                catalog.find(node.type()).filter(spec -> spec.runtime() == ActivityCatalog.Runtime.DESIGN_ONLY)
                        .ifPresent(spec -> problems.add("'" + node.displayName() + "' (" + spec.label()
                                + ") cannot run yet: " + spec.runtimeNote()));
                if (ActivityCatalog.INVOKE_WORKFLOW.equals(node.type())) {
                    String id = ActivityCatalog.Config.string(node, "automationId");
                    long number = ActivityCatalog.Config.integer(node, "version").orElse(0L);
                    if (seen.add(id + "@" + number)) {
                        try {
                            environment.subWorkflow(UUID.fromString(id), (int) number).map(SubWorkflow::definition)
                                    .ifPresent(pending::push);
                        } catch (IllegalArgumentException ignored) {
                            // reported by validation
                        }
                    }
                }
            }
        }
        return problems;
    }
}
