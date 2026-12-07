package com.studioautomation.platform.orchestration.internal;

import java.sql.Array;
import java.sql.SQLException;
import java.time.DateTimeException;
import java.time.LocalDate;
import java.time.OffsetDateTime;
import java.time.ZoneId;
import java.time.ZoneOffset;
import java.time.ZonedDateTime;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import java.util.UUID;

import org.springframework.context.event.EventListener;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.scheduling.support.CronExpression;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Propagation;
import org.springframework.transaction.annotation.Transactional;

import com.studioautomation.platform.controlcenter.AutomationDirectory;
import com.studioautomation.platform.controlcenter.AutomationDirectory.AutomationRef;
import com.studioautomation.platform.identity.AccessControl;
import com.studioautomation.platform.identity.CurrentUser;
import com.studioautomation.platform.identity.CurrentUserProvider;
import com.studioautomation.platform.identity.MemberDirectory;
import com.studioautomation.platform.identity.Permission;
import com.studioautomation.platform.identity.WorkspaceScope;
import com.studioautomation.platform.orchestration.ExecutionFinishedEvent;
import com.studioautomation.platform.orchestration.ExecutionStatus;
import com.studioautomation.platform.orchestration.internal.EngineTasks.Kind;
import com.studioautomation.platform.orchestration.internal.ExecutionFactory.TriggerType;
import com.studioautomation.platform.shared.audit.AuditPublisher;
import com.studioautomation.platform.shared.tenant.TenantContext;
import com.studioautomation.platform.shared.web.ApiException;

/**
 * Schedules (once or cron, in a time zone, with excluded dates and a misfire policy) and completion
 * triggers (run when another automation ends with chosen statuses). A trigger runs with its owner's
 * authority, re-checked at every fire. Each fire has a unique trigger key, so a fire processed twice
 * creates one execution. Completion chains stop at depth {@value #MAX_CHAIN_DEPTH}.
 */
@Service
public class TriggerService {

    static final int MAX_CHAIN_DEPTH = 10;

    private final JdbcClient jdbc;
    private final AccessControl access;
    private final CurrentUserProvider currentUser;
    private final MemberDirectory members;
    private final AuditPublisher audit;
    private final AutomationDirectory directory;
    private final ExecutionFactory factory;
    private final ExecutionLifecycle lifecycle;
    private final EngineTasks tasks;
    private final EngineProperties properties;
    private final Json json;

    TriggerService(JdbcClient jdbc, AccessControl access, CurrentUserProvider currentUser, MemberDirectory members,
                   AuditPublisher audit, AutomationDirectory directory, ExecutionFactory factory,
                   ExecutionLifecycle lifecycle, EngineTasks tasks, EngineProperties properties, Json json) {
        this.jdbc = jdbc;
        this.access = access;
        this.currentUser = currentUser;
        this.members = members;
        this.audit = audit;
        this.directory = directory;
        this.factory = factory;
        this.lifecycle = lifecycle;
        this.tasks = tasks;
        this.properties = properties;
        this.json = json;
    }

    public record TriggerInput(String name, UUID automationId, int versionNumber, UUID environmentId, String kind,
                               Map<String, Object> inputs, String scheduleType, OffsetDateTime runAt, String cron,
                               String timeZone, OffsetDateTime startAt, OffsetDateTime endAt, List<LocalDate> excludedDates,
                               String misfirePolicy, UUID sourceAutomationId, List<String> sourceStatuses,
                               String upstreamArgument) {
    }

    public record TriggerView(UUID id, UUID workspaceId, UUID automationId, String automationName, int versionNumber,
                              UUID environmentId, String name, String kind, boolean enabled, Object inputs,
                              UUID ownerUserId, String scheduleType, OffsetDateTime runAt, String cron, String timeZone,
                              OffsetDateTime startAt, OffsetDateTime endAt, List<LocalDate> excludedDates,
                              String misfirePolicy, OffsetDateTime nextFireAt, OffsetDateTime lastFiredAt,
                              UUID sourceAutomationId, String sourceAutomationName, List<String> sourceStatuses,
                              String upstreamArgument, OffsetDateTime createdAt, OffsetDateTime updatedAt, long version) {
    }

    public record TriggerEventView(String event, OffsetDateTime fireTime, UUID executionId, String detail,
                                   OffsetDateTime occurredAt) {
    }

    private record Row(UUID id, UUID tenantId, UUID workspaceId, UUID automationId, int versionNumber, UUID environmentId,
                       String name, String kind, boolean enabled, String inputs, UUID ownerUserId, String scheduleType,
                       OffsetDateTime runAt, String cron, String timeZone, OffsetDateTime startAt, OffsetDateTime endAt,
                       List<LocalDate> excludedDates, String misfirePolicy, OffsetDateTime nextFireAt,
                       OffsetDateTime lastFiredAt, UUID sourceAutomationId, List<String> sourceStatuses,
                       String upstreamArgument, OffsetDateTime createdAt, OffsetDateTime updatedAt, long version) {
    }

    private static final String COLUMNS = """
            id, tenant_id, workspace_id, automation_id, version_number, environment_id, name, kind, enabled,
            inputs::text as inputs, owner_user_id, schedule_type, run_at, cron, time_zone, start_at, end_at, excluded_dates,
            misfire_policy, next_fire_at, last_fired_at, source_automation_id, source_statuses, upstream_argument,
            created_at, updated_at, version""";

    private static final Set<String> FINISHED_STATUSES = Set.of("SUCCEEDED", "FAILED", "CANCELLED", "TIMED_OUT",
            "NEEDS_REVIEW");

    // ------------------------------------------------------------------------------------------
    // Management
    // ------------------------------------------------------------------------------------------

    @Transactional(readOnly = true)
    public List<TriggerView> list(UUID automationId) {
        WorkspaceScope scope = access.scope(Permission.EXECUTION_READ);
        if (scope.isEmpty()) {
            return List.of();
        }
        String filter = automationId == null ? "" : " and automation_id = :a";
        var spec = jdbc.sql("select " + COLUMNS + " from automation_trigger where tenant_id = :t" + filter
                + " order by lower(name)").param("t", TenantContext.require());
        if (automationId != null) {
            spec = spec.param("a", automationId);
        }
        return views(spec.query((rs, i) -> row(rs)).list().stream().filter(r -> scope.includes(r.workspaceId())).toList());
    }

    @Transactional(readOnly = true)
    public TriggerView get(UUID triggerId) {
        return views(List.of(readable(triggerId))).getFirst();
    }

    @Transactional(readOnly = true)
    public List<TriggerEventView> events(UUID triggerId) {
        readable(triggerId);
        return jdbc.sql("""
                        select event, fire_time, execution_id, detail, occurred_at from trigger_event
                         where tenant_id = :t and trigger_id = :id order by occurred_at desc, id desc limit 200""")
                .param("t", TenantContext.require()).param("id", triggerId)
                .query((rs, i) -> new TriggerEventView(rs.getString("event"), rs.getObject("fire_time", OffsetDateTime.class),
                        rs.getObject("execution_id", UUID.class), rs.getString("detail"),
                        rs.getObject("occurred_at", OffsetDateTime.class)))
                .list();
    }

    @Transactional
    public TriggerView create(TriggerInput input) {
        CurrentUser user = currentUser.get();
        AutomationRef automation = checkInput(input);
        OffsetDateTime now = lifecycle.now();
        OffsetDateTime next = "SCHEDULE".equals(input.kind()) ? firstFire(input, now) : null;
        UUID id = jdbc.sql("""
                        insert into automation_trigger (tenant_id, workspace_id, automation_id, version_number, environment_id,
                                                        name, kind, enabled, inputs, owner_user_id, schedule_type, run_at, cron,
                                                        time_zone, start_at, end_at, excluded_dates, misfire_policy,
                                                        next_fire_at, source_automation_id, source_statuses,
                                                        upstream_argument, created_by)
                        values (:t, :ws, :a, :n, :env, :name, :kind, true, cast(:in as jsonb), :u, :st, :runAt, :cron, :tz,
                                :start, :end, cast(:ex as date[]), :misfire, :next, :src, cast(:srcSt as text[]), :up, :u)
                        returning id""")
                .param("t", TenantContext.require()).param("ws", automation.workspaceId()).param("a", automation.id())
                .param("n", input.versionNumber()).param("env", input.environmentId()).param("name", input.name().strip())
                .param("kind", input.kind()).param("in", json.write(inputs(input))).param("u", user.id())
                .param("st", schedule(input) ? input.scheduleType() : null)
                .param("runAt", schedule(input) ? input.runAt() : null)
                .param("cron", schedule(input) && "CRON".equals(input.scheduleType()) ? normalizeCron(input.cron()) : null)
                .param("tz", schedule(input) ? zone(input).getId() : null).param("start", input.startAt())
                .param("end", input.endAt()).param("ex", dates(input.excludedDates()))
                .param("misfire", input.misfirePolicy() == null ? "SKIP" : input.misfirePolicy()).param("next", next)
                .param("src", schedule(input) ? null : input.sourceAutomationId())
                .param("srcSt", schedule(input) ? "{}" : textArray(input.sourceStatuses()))
                .param("up", schedule(input) ? null : blankToNull(input.upstreamArgument()))
                .query(UUID.class).single();
        event(id, "CREATED", null, null, "Created by " + user.email(), now);
        scheduleFire(id, next);
        audit.record(user.actor(), "TRIGGER_CREATED", "trigger", id, Map.of("name", input.name().strip(),
                "kind", input.kind(), "automationId", automation.id().toString()));
        return get(id);
    }

    @Transactional
    public TriggerView update(UUID triggerId, TriggerInput input, long version) {
        CurrentUser user = currentUser.get();
        Row existing = readable(triggerId);
        access.require(Permission.TRIGGER_MANAGE, existing.workspaceId());
        if (!existing.kind().equals(input.kind())) {
            throw ApiException.badRequest("A trigger's kind cannot change; create a new trigger instead.");
        }
        AutomationRef automation = checkInput(input);
        OffsetDateTime now = lifecycle.now();
        OffsetDateTime next = schedule(input) && existing.enabled() ? firstFire(input, now) : null;
        int updated = jdbc.sql("""
                        update automation_trigger set name = :name, automation_id = :a, workspace_id = :ws,
                               version_number = :n, environment_id = :env, inputs = cast(:in as jsonb), owner_user_id = :u,
                               schedule_type = :st, run_at = :runAt, cron = :cron, time_zone = :tz, start_at = :start,
                               end_at = :end, excluded_dates = cast(:ex as date[]), misfire_policy = :misfire,
                               next_fire_at = :next, source_automation_id = :src, source_statuses = cast(:srcSt as text[]),
                               upstream_argument = :up, updated_at = now(), version = version + 1
                         where tenant_id = :t and id = :id and version = :v""")
                .param("name", input.name().strip()).param("a", automation.id()).param("ws", automation.workspaceId())
                .param("n", input.versionNumber()).param("env", input.environmentId()).param("in", json.write(inputs(input)))
                .param("u", user.id()).param("st", schedule(input) ? input.scheduleType() : null)
                .param("runAt", schedule(input) ? input.runAt() : null)
                .param("cron", schedule(input) && "CRON".equals(input.scheduleType()) ? normalizeCron(input.cron()) : null)
                .param("tz", schedule(input) ? zone(input).getId() : null).param("start", input.startAt())
                .param("end", input.endAt()).param("ex", dates(input.excludedDates()))
                .param("misfire", input.misfirePolicy() == null ? "SKIP" : input.misfirePolicy()).param("next", next)
                .param("src", schedule(input) ? null : input.sourceAutomationId())
                .param("srcSt", schedule(input) ? "{}" : textArray(input.sourceStatuses()))
                .param("up", schedule(input) ? null : blankToNull(input.upstreamArgument()))
                .param("t", TenantContext.require()).param("id", triggerId).param("v", version).update();
        if (updated == 0) {
            throw ApiException.staleVersion("The trigger");
        }
        event(triggerId, "UPDATED", null, null, "Updated by " + user.email() + "; now runs as them", now);
        scheduleFire(triggerId, next);
        audit.record(user.actor(), "TRIGGER_UPDATED", "trigger", triggerId, Map.of("name", input.name().strip()));
        return get(triggerId);
    }

    @Transactional
    public TriggerView setEnabled(UUID triggerId, boolean enabled) {
        CurrentUser user = currentUser.get();
        Row t = readable(triggerId);
        access.require(Permission.TRIGGER_MANAGE, t.workspaceId());
        if (t.enabled() == enabled) {
            return get(triggerId);
        }
        OffsetDateTime now = lifecycle.now();
        OffsetDateTime next = null;
        if (enabled && "SCHEDULE".equals(t.kind())) {
            next = "ONCE".equals(t.scheduleType()) ? (t.runAt().isAfter(now) ? t.runAt() : null)
                    : nextCron(t.cron(), ZoneId.of(t.timeZone()), max(now, t.startAt()), t.endAt());
        }
        jdbc.sql("""
                        update automation_trigger set enabled = :e, next_fire_at = :next, updated_at = now(),
                               version = version + 1 where id = :id""")
                .param("e", enabled).param("next", next).param("id", triggerId).update();
        event(triggerId, enabled ? "ENABLED" : "DISABLED", null, null, (enabled ? "Enabled" : "Disabled") + " by "
                + user.email(), now);
        scheduleFire(triggerId, next);
        audit.record(user.actor(), enabled ? "TRIGGER_ENABLED" : "TRIGGER_DISABLED", "trigger", triggerId,
                Map.of("name", t.name()));
        return get(triggerId);
    }

    /** The next fire times of a cron expression, for the editor's preview. */
    public List<OffsetDateTime> preview(String cron, String timeZone, int count) {
        ZoneId zone = zoneOf(timeZone);
        CronExpression expression = parseCron(cron);
        List<OffsetDateTime> times = new ArrayList<>();
        ZonedDateTime at = lifecycle.now().atZoneSameInstant(zone);
        for (int i = 0; i < Math.clamp(count, 1, 20); i++) {
            at = expression.next(at);
            if (at == null) {
                break;
            }
            times.add(at.toOffsetDateTime());
        }
        return times;
    }

    private AutomationRef checkInput(TriggerInput input) {
        AutomationRef automation = directory.automation(input.automationId())
                .orElseThrow(() -> ApiException.badRequest("The automation does not exist."));
        access.require(Permission.TRIGGER_MANAGE, automation.workspaceId());
        access.require(Permission.EXECUTION_RUN, automation.workspaceId());
        var version = directory.version(automation.id(), input.versionNumber())
                .orElseThrow(() -> ApiException.badRequest("Version " + input.versionNumber() + " does not exist."));
        if (!"PUBLISHED".equals(version.status())) {
            throw ApiException.badRequest("Version " + input.versionNumber() + " is not published.");
        }
        if (input.environmentId() != null && directory.environmentStatus(input.environmentId()).isEmpty()) {
            throw ApiException.badRequest("The environment does not exist.");
        }
        switch (input.kind()) {
            case "SCHEDULE" -> {
                if ("ONCE".equals(input.scheduleType())) {
                    if (input.runAt() == null) {
                        throw ApiException.badRequest("A one-time schedule needs runAt.");
                    }
                } else if ("CRON".equals(input.scheduleType())) {
                    parseCron(input.cron());
                    zone(input);
                } else {
                    throw ApiException.badRequest("scheduleType must be ONCE or CRON.");
                }
                if (input.startAt() != null && input.endAt() != null && !input.endAt().isAfter(input.startAt())) {
                    throw ApiException.badRequest("endAt must be after startAt.");
                }
            }
            case "COMPLETION" -> {
                if (input.sourceAutomationId() == null || directory.automation(input.sourceAutomationId()).isEmpty()) {
                    throw ApiException.badRequest("A completion trigger needs an existing source automation.");
                }
                if (input.sourceStatuses() == null || input.sourceStatuses().isEmpty()
                        || !FINISHED_STATUSES.containsAll(input.sourceStatuses())) {
                    throw ApiException.badRequest("sourceStatuses must name end statuses: " + FINISHED_STATUSES);
                }
            }
            default -> throw ApiException.badRequest("kind must be SCHEDULE or COMPLETION.");
        }
        return automation;
    }

    // ------------------------------------------------------------------------------------------
    // Engine side
    // ------------------------------------------------------------------------------------------

    /** Fires a due schedule. Called by the engine; safe to repeat. */
    @Transactional
    void fire(UUID triggerId) {
        Optional<Row> locked = jdbc.sql("select " + COLUMNS + " from automation_trigger where tenant_id = :t and id = :id"
                        + " for update")
                .param("t", TenantContext.require()).param("id", triggerId).query((rs, i) -> row(rs)).optional();
        if (locked.isEmpty()) {
            return;
        }
        Row t = locked.get();
        OffsetDateTime now = lifecycle.now();
        if (!t.enabled() || !"SCHEDULE".equals(t.kind()) || t.nextFireAt() == null) {
            tasks.cancel(Kind.FIRE_TRIGGER, t.id());
            return;
        }
        if (t.nextFireAt().isAfter(now)) {
            tasks.schedule(Kind.FIRE_TRIGGER, t.tenantId(), t.id(), t.nextFireAt(), 70);
            return;
        }
        OffsetDateTime fireTime = t.nextFireAt();
        boolean late = fireTime.plus(properties.misfireGrace()).isBefore(now);
        ZoneId zone = t.timeZone() == null ? ZoneOffset.UTC : ZoneId.of(t.timeZone());
        // Next fire: for a misfire, from now (missed fires in between are not made up).
        OffsetDateTime next = "ONCE".equals(t.scheduleType()) ? null
                : nextCron(t.cron(), zone, late ? now : fireTime, t.endAt());
        if (t.endAt() != null && fireTime.isAfter(t.endAt())) {
            event(t.id(), "MISSED", fireTime, null, "After the schedule's end", now);
            next = null;
        } else if (late && "SKIP".equals(t.misfirePolicy())) {
            event(t.id(), "MISSED", fireTime, null, "Missed by " + java.time.Duration.between(fireTime, now).toSeconds()
                    + " s (engine was not running); skipped by the misfire policy", now);
        } else if (t.excludedDates().contains(fireTime.atZoneSameInstant(zone).toLocalDate())) {
            event(t.id(), "SKIPPED_CALENDAR", fireTime, null, "Excluded date "
                    + fireTime.atZoneSameInstant(zone).toLocalDate(), now);
        } else {
            launch(t, fireTime, late, now);
        }
        jdbc.sql("""
                        update automation_trigger set next_fire_at = :next, last_fired_at = :fired where id = :id""")
                .param("next", next).param("fired", fireTime).param("id", t.id()).update();
        scheduleFire(t.id(), next);
    }

    private void launch(Row t, OffsetDateTime fireTime, boolean late, OffsetDateTime now) {
        Optional<String> problem = ownerProblem(t);
        if (problem.isPresent()) {
            event(t.id(), "FAILED", fireTime, null, problem.get(), now);
            return;
        }
        String owner = members.activeMemberEmail(t.ownerUserId()).orElseThrow();
        ExecutionFactory.Created created = factory.create(new ExecutionFactory.Request(t.automationId(),
                t.versionNumber(), t.environmentId(), json.map(t.inputs()), 50, TriggerType.SCHEDULE, t.id(),
                "schedule:" + t.id() + ":" + fireTime.toInstant().toEpochMilli(), null, null, 0, t.ownerUserId(), null,
                new AuditPublisher.Actor(null, "schedule " + t.name() + " (owner " + owner + ")")));
        if (created.created()) {
            event(t.id(), "FIRED", fireTime, created.execution().id(), late ? "Late fire (misfire policy RUN_ONCE)" : "",
                    now);
        }
    }

    private Optional<String> ownerProblem(Row t) {
        if (members.activeMemberEmail(t.ownerUserId()).isEmpty()) {
            return Optional.of("The trigger's owner is no longer an active member; a member with trigger:manage must"
                    + " save the trigger to take it over.");
        }
        if (!members.has(t.ownerUserId(), Permission.EXECUTION_RUN, t.workspaceId())) {
            return Optional.of("The trigger's owner no longer holds execution:run for the workspace.");
        }
        return Optional.empty();
    }

    /** Completion triggers: in the transaction that ended the source execution. */
    @EventListener
    @Transactional(propagation = Propagation.MANDATORY)
    void on(ExecutionFinishedEvent event) {
        List<Row> triggers = jdbc.sql("select " + COLUMNS + " from automation_trigger where tenant_id = :t"
                        + " and kind = 'COMPLETION' and enabled and source_automation_id = :a"
                        + " and :status = any(source_statuses)")
                .param("t", event.tenantId()).param("a", event.automationId()).param("status", event.status().name())
                .query((rs, i) -> row(rs)).list();
        if (triggers.isEmpty()) {
            return;
        }
        ExecutionRow source = lifecycle.find(event.executionId()).orElseThrow();
        OffsetDateTime now = lifecycle.now();
        for (Row t : triggers) {
            if (source.chainDepth() + 1 > MAX_CHAIN_DEPTH) {
                event(t.id(), "FAILED", null, null, "Not started: completion chains stop at depth " + MAX_CHAIN_DEPTH
                        + " (source execution " + source.id() + ")", now);
                continue;
            }
            Optional<String> problem = ownerProblem(t);
            if (problem.isPresent()) {
                event(t.id(), "FAILED", null, null, problem.get(), now);
                continue;
            }
            Map<String, Object> inputs = new LinkedHashMap<>(json.map(t.inputs()));
            if (t.upstreamArgument() != null) {
                Map<String, Object> upstream = new LinkedHashMap<>();
                upstream.put("executionId", source.id().toString());
                upstream.put("automationId", source.automationId().toString());
                upstream.put("status", event.status().name());
                upstream.put("outputs", source.outputs() == null ? Map.of() : json.map(source.outputs()));
                inputs.put(t.upstreamArgument(), upstream);
            }
            ExecutionFactory.Created created = factory.create(new ExecutionFactory.Request(t.automationId(),
                    t.versionNumber(), t.environmentId(), inputs, source.priority(), TriggerType.AUTOMATION_COMPLETED,
                    t.id(), "completion:" + t.id() + ":" + source.id(), null, null, source.chainDepth() + 1,
                    t.ownerUserId(), null, new AuditPublisher.Actor(null, "trigger " + t.name())));
            if (created.created()) {
                event(t.id(), "FIRED", now, created.execution().id(), "After execution " + source.id() + " ended "
                        + event.status(), now);
            }
        }
    }

    // ------------------------------------------------------------------------------------------

    private void scheduleFire(UUID triggerId, OffsetDateTime next) {
        if (next == null) {
            tasks.cancel(Kind.FIRE_TRIGGER, triggerId);
        } else {
            tasks.schedule(Kind.FIRE_TRIGGER, TenantContext.require(), triggerId, next, 70);
        }
    }

    private OffsetDateTime firstFire(TriggerInput input, OffsetDateTime now) {
        if ("ONCE".equals(input.scheduleType())) {
            if (!input.runAt().isAfter(now)) {
                throw ApiException.badRequest("runAt must be in the future.");
            }
            return input.runAt();
        }
        OffsetDateTime next = nextCron(normalizeCron(input.cron()), zone(input), max(now, input.startAt()), input.endAt());
        if (next == null) {
            throw ApiException.badRequest("The schedule would never fire.");
        }
        return next;
    }

    private static OffsetDateTime nextCron(String cron, ZoneId zone, OffsetDateTime after, OffsetDateTime endAt) {
        ZonedDateTime next = CronExpression.parse(cron).next(after.atZoneSameInstant(zone));
        if (next == null || (endAt != null && next.toOffsetDateTime().isAfter(endAt))) {
            return null;
        }
        return next.toOffsetDateTime().withOffsetSameInstant(ZoneOffset.UTC);
    }

    private static OffsetDateTime max(OffsetDateTime a, OffsetDateTime b) {
        return b == null || a.isAfter(b) ? a : b.minusSeconds(1);
    }

    /** Accepts standard five-field cron (minute precision) as well as Spring's six fields. */
    static String normalizeCron(String cron) {
        String trimmed = cron == null ? "" : cron.strip();
        return trimmed.split("\\s+").length == 5 ? "0 " + trimmed : trimmed;
    }

    private static CronExpression parseCron(String cron) {
        try {
            String normalized = normalizeCron(cron);
            if (normalized.split("\\s+")[0].matches(".*[*/,-].*") && !normalized.startsWith("0 ")) {
                throw ApiException.badRequest("Schedules may fire at most once a minute; the seconds field must be 0.");
            }
            return CronExpression.parse(normalized);
        } catch (IllegalArgumentException e) {
            throw ApiException.badRequest("Invalid cron expression: " + e.getMessage());
        }
    }

    private static ZoneId zone(TriggerInput input) {
        return zoneOf(input.timeZone() == null ? "UTC" : input.timeZone());
    }

    private static ZoneId zoneOf(String timeZone) {
        try {
            return ZoneId.of(timeZone == null ? "UTC" : timeZone);
        } catch (DateTimeException e) {
            throw ApiException.badRequest("Unknown time zone: " + timeZone);
        }
    }

    private static boolean schedule(TriggerInput input) {
        return "SCHEDULE".equals(input.kind());
    }

    private static Map<String, Object> inputs(TriggerInput input) {
        return input.inputs() == null ? Map.of() : input.inputs();
    }

    private static String blankToNull(String s) {
        return s == null || s.isBlank() ? null : s.strip();
    }

    private static String dates(List<LocalDate> dates) {
        return dates == null ? "{}" : "{" + String.join(",", dates.stream().distinct().map(LocalDate::toString).toList())
                + "}";
    }

    private static String textArray(List<String> values) {
        return values == null ? "{}" : "{" + String.join(",", values) + "}";
    }

    private void event(UUID triggerId, String event, OffsetDateTime fireTime, UUID executionId, String detail,
                       OffsetDateTime at) {
        jdbc.sql("""
                        insert into trigger_event (tenant_id, trigger_id, event, fire_time, execution_id, detail, occurred_at)
                        values (:t, :id, :ev, :fire, :e, :d, :at)""")
                .param("t", TenantContext.require()).param("id", triggerId).param("ev", event).param("fire", fireTime)
                .param("e", executionId).param("d", detail == null ? "" : detail).param("at", at).update();
    }

    private Row readable(UUID triggerId) {
        Row t = jdbc.sql("select " + COLUMNS + " from automation_trigger where tenant_id = :t and id = :id")
                .param("t", TenantContext.require()).param("id", triggerId).query((rs, i) -> row(rs)).optional()
                .orElseThrow(() -> ApiException.notFound("Trigger"));
        if (!access.has(Permission.EXECUTION_READ, t.workspaceId())) {
            throw ApiException.notFound("Trigger");
        }
        return t;
    }

    private Row row(java.sql.ResultSet rs) throws SQLException {
        return new Row(rs.getObject("id", UUID.class), rs.getObject("tenant_id", UUID.class),
                rs.getObject("workspace_id", UUID.class), rs.getObject("automation_id", UUID.class),
                rs.getInt("version_number"), rs.getObject("environment_id", UUID.class), rs.getString("name"),
                rs.getString("kind"), rs.getBoolean("enabled"), rs.getString("inputs"),
                rs.getObject("owner_user_id", UUID.class), rs.getString("schedule_type"),
                rs.getObject("run_at", OffsetDateTime.class), rs.getString("cron"), rs.getString("time_zone"),
                rs.getObject("start_at", OffsetDateTime.class), rs.getObject("end_at", OffsetDateTime.class),
                dateList(rs.getArray("excluded_dates")), rs.getString("misfire_policy"),
                rs.getObject("next_fire_at", OffsetDateTime.class), rs.getObject("last_fired_at", OffsetDateTime.class),
                rs.getObject("source_automation_id", UUID.class), textList(rs.getArray("source_statuses")),
                rs.getString("upstream_argument"), rs.getObject("created_at", OffsetDateTime.class),
                rs.getObject("updated_at", OffsetDateTime.class), rs.getLong("version"));
    }

    private static List<LocalDate> dateList(Array array) throws SQLException {
        if (array == null) {
            return List.of();
        }
        return Arrays.stream((Object[]) array.getArray()).map(o -> o instanceof java.sql.Date d ? d.toLocalDate()
                : LocalDate.parse(o.toString())).toList();
    }

    private static List<String> textList(Array array) throws SQLException {
        return array == null ? List.of() : Arrays.stream((Object[]) array.getArray()).map(String::valueOf).toList();
    }

    private List<TriggerView> views(List<Row> rows) {
        Set<UUID> ids = new HashSet<>();
        rows.forEach(r -> {
            ids.add(r.automationId());
            if (r.sourceAutomationId() != null) {
                ids.add(r.sourceAutomationId());
            }
        });
        Map<UUID, String> names = directory.automationNames(ids);
        return rows.stream().map(r -> new TriggerView(r.id(), r.workspaceId(), r.automationId(),
                names.getOrDefault(r.automationId(), "Automation"), r.versionNumber(), r.environmentId(), r.name(),
                r.kind(), r.enabled(), json.map(r.inputs()), r.ownerUserId(), r.scheduleType(), r.runAt(), r.cron(),
                r.timeZone(), r.startAt(), r.endAt(), r.excludedDates(), r.misfirePolicy(), r.nextFireAt(),
                r.lastFiredAt(), r.sourceAutomationId(), r.sourceAutomationId() == null ? null
                : names.get(r.sourceAutomationId()), r.sourceStatuses(), r.upstreamArgument(), r.createdAt(),
                r.updatedAt(), r.version())).toList();
    }
}
