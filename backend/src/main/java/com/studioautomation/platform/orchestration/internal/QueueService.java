package com.studioautomation.platform.orchestration.internal;

import java.math.BigDecimal;
import java.time.OffsetDateTime;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import java.util.UUID;

import org.springframework.context.event.EventListener;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Propagation;
import org.springframework.transaction.annotation.Transactional;

import com.studioautomation.platform.controlcenter.AutomationDirectory;
import com.studioautomation.platform.controlcenter.AutomationDirectory.AutomationRef;
import com.studioautomation.platform.identity.AccessControl;
import com.studioautomation.platform.identity.CurrentUser;
import com.studioautomation.platform.identity.CurrentUserProvider;
import com.studioautomation.platform.identity.Permission;
import com.studioautomation.platform.identity.WorkspaceScope;
import com.studioautomation.platform.orchestration.ExecutionFinishedEvent;
import com.studioautomation.platform.orchestration.ExecutionStatus;
import com.studioautomation.platform.orchestration.internal.EngineTasks.Kind;
import com.studioautomation.platform.orchestration.internal.ExecutionFactory.TriggerType;
import com.studioautomation.platform.shared.audit.AuditPublisher;
import com.studioautomation.platform.shared.audit.AuditPublisher.Actor;
import com.studioautomation.platform.shared.tenant.TenantContext;
import com.studioautomation.platform.shared.web.ApiException;
import com.studioautomation.platform.shared.web.PageResponse;

/**
 * Work queues (ADR-0006). Each queue runs one published automation version per work item, passing
 * the item's payload as one input argument, with at most {@code max_concurrency} items in progress.
 * Failed items are retried with exponential backoff until {@code max_attempts}, then dead-lettered.
 * Business errors (error codes starting with {@code Business}) and validation failures are not
 * retried. Every item change is recorded in {@code work_item_event}.
 */
@Service
public class QueueService {

    private final JdbcClient jdbc;
    private final AccessControl access;
    private final CurrentUserProvider currentUser;
    private final AuditPublisher audit;
    private final AutomationDirectory directory;
    private final ExecutionFactory factory;
    private final ExecutionLifecycle lifecycle;
    private final EngineTasks tasks;
    private final Json json;

    QueueService(JdbcClient jdbc, AccessControl access, CurrentUserProvider currentUser, AuditPublisher audit,
                 AutomationDirectory directory, ExecutionFactory factory, ExecutionLifecycle lifecycle, EngineTasks tasks,
                 Json json) {
        this.jdbc = jdbc;
        this.access = access;
        this.currentUser = currentUser;
        this.audit = audit;
        this.directory = directory;
        this.factory = factory;
        this.lifecycle = lifecycle;
        this.tasks = tasks;
        this.json = json;
    }

    public record QueueInput(String name, String description, UUID automationId, int versionNumber, UUID environmentId,
                             String itemArgument, int maxConcurrency, int maxAttempts, int retryInitialSeconds,
                             BigDecimal retryBackoff) {
    }

    public record QueueView(UUID id, UUID workspaceId, String name, String description, UUID automationId,
                            String automationName, int versionNumber, UUID environmentId, String itemArgument,
                            int maxConcurrency, int maxAttempts, int retryInitialSeconds, BigDecimal retryBackoff,
                            String status, UUID ownerUserId, OffsetDateTime createdAt, OffsetDateTime updatedAt,
                            long version, Map<String, Long> counts) {
    }

    private record QueueRow(UUID id, UUID tenantId, UUID workspaceId, String name, String description, UUID automationId,
                            int versionNumber, UUID environmentId, String itemArgument, int maxConcurrency,
                            int maxAttempts, int retryInitialSeconds, BigDecimal retryBackoff, String status,
                            UUID ownerUserId, OffsetDateTime createdAt, OffsetDateTime updatedAt, long version) {
    }

    public record ItemView(UUID id, UUID queueId, String reference, Object payload, int priority, String status,
                           int attempts, OffsetDateTime nextAttemptAt, UUID executionId, Object result, Object lastError,
                           OffsetDateTime createdAt, OffsetDateTime updatedAt, long version) {
    }

    public record ItemEventView(String event, String fromStatus, String toStatus, UUID executionId, String detail,
                                String actor, OffsetDateTime occurredAt) {
    }

    public record ItemDetail(ItemView item, List<ItemEventView> events) {
    }

    private static final String QUEUE_COLUMNS = """
            id, tenant_id, workspace_id, name, description, automation_id, version_number, environment_id, item_argument,
            max_concurrency, max_attempts, retry_initial_seconds, retry_backoff, status, owner_user_id, created_at,
            updated_at, version""";

    private static final String ITEM_COLUMNS = """
            id, queue_id, reference, payload::text as payload, priority, status, attempts, next_attempt_at, execution_id,
            result::text as result, last_error::text as last_error, created_at, updated_at, version""";

    // ------------------------------------------------------------------------------------------
    // Queues
    // ------------------------------------------------------------------------------------------

    @Transactional(readOnly = true)
    public List<QueueView> list() {
        WorkspaceScope scope = access.scope(Permission.QUEUE_READ);
        if (scope.isEmpty()) {
            return List.of();
        }
        List<QueueRow> rows = jdbc.sql("select " + QUEUE_COLUMNS + " from work_queue where tenant_id = :t"
                        + " and status <> 'ARCHIVED' order by lower(name)")
                .param("t", TenantContext.require()).query(QueueRow.class).list().stream()
                .filter(q -> scope.includes(q.workspaceId())).toList();
        return views(rows);
    }

    @Transactional(readOnly = true)
    public QueueView get(UUID queueId) {
        return views(List.of(readable(queueId))).getFirst();
    }

    @Transactional
    public QueueView create(QueueInput input) {
        CurrentUser user = currentUser.get();
        AutomationRef automation = checkTarget(input);
        access.require(Permission.QUEUE_MANAGE, automation.workspaceId());
        access.require(Permission.EXECUTION_RUN, automation.workspaceId());
        UUID id;
        try {
            id = jdbc.sql("""
                            insert into work_queue (tenant_id, workspace_id, name, description, automation_id, version_number,
                                                    environment_id, item_argument, max_concurrency, max_attempts,
                                                    retry_initial_seconds, retry_backoff, owner_user_id, created_by)
                            values (:t, :ws, :name, :d, :a, :n, :env, :arg, :mc, :ma, :ri, :rb, :u, :u)
                            returning id""")
                    .param("t", TenantContext.require()).param("ws", automation.workspaceId())
                    .param("name", input.name().strip()).param("d", input.description() == null ? "" : input.description())
                    .param("a", automation.id()).param("n", input.versionNumber()).param("env", input.environmentId())
                    .param("arg", input.itemArgument()).param("mc", input.maxConcurrency()).param("ma", input.maxAttempts())
                    .param("ri", input.retryInitialSeconds()).param("rb", input.retryBackoff()).param("u", user.id())
                    .query(UUID.class).single();
        } catch (DuplicateKeyException e) {
            throw ApiException.conflict("A queue with this name already exists in the workspace.");
        }
        audit.record(user.actor(), "QUEUE_CREATED", "work_queue", id, Map.of("name", input.name().strip(),
                "automationId", automation.id().toString(), "versionNumber", input.versionNumber()));
        return get(id);
    }

    @Transactional
    public QueueView update(UUID queueId, QueueInput input, String status, long version) {
        CurrentUser user = currentUser.get();
        QueueRow queue = readable(queueId);
        access.require(Permission.QUEUE_MANAGE, queue.workspaceId());
        AutomationRef automation = checkTarget(input);
        if (!automation.workspaceId().equals(queue.workspaceId())) {
            throw ApiException.badRequest("A queue's automation must stay in the queue's workspace.");
        }
        access.require(Permission.EXECUTION_RUN, automation.workspaceId());
        int updated;
        try {
            updated = jdbc.sql("""
                            update work_queue set name = :name, description = :d, automation_id = :a, version_number = :n,
                                   environment_id = :env, item_argument = :arg, max_concurrency = :mc, max_attempts = :ma,
                                   retry_initial_seconds = :ri, retry_backoff = :rb, status = :s, owner_user_id = :u,
                                   updated_at = now(), version = version + 1
                             where tenant_id = :t and id = :id and version = :v""")
                    .param("name", input.name().strip()).param("d", input.description() == null ? "" : input.description())
                    .param("a", automation.id()).param("n", input.versionNumber()).param("env", input.environmentId())
                    .param("arg", input.itemArgument()).param("mc", input.maxConcurrency()).param("ma", input.maxAttempts())
                    .param("ri", input.retryInitialSeconds()).param("rb", input.retryBackoff()).param("s", status)
                    .param("u", user.id()).param("t", TenantContext.require()).param("id", queueId).param("v", version)
                    .update();
        } catch (DuplicateKeyException e) {
            throw ApiException.conflict("A queue with this name already exists in the workspace.");
        }
        if (updated == 0) {
            throw ApiException.staleVersion("The queue");
        }
        Map<String, Object> details = new LinkedHashMap<>();
        details.put("name", input.name().strip());
        details.put("status", status);
        details.put("versionNumber", input.versionNumber());
        details.put("maxConcurrency", input.maxConcurrency());
        audit.record(user.actor(), "QUEUE_UPDATED", "work_queue", queueId, details);
        if ("ACTIVE".equals(status)) {
            tasks.requestBy(Kind.DISPATCH_QUEUE, queue.tenantId(), queueId, lifecycle.now(), 60);
        }
        return get(queueId);
    }

    private AutomationRef checkTarget(QueueInput input) {
        AutomationRef automation = directory.automation(input.automationId())
                .orElseThrow(() -> ApiException.badRequest("The automation does not exist."));
        var version = directory.version(automation.id(), input.versionNumber())
                .orElseThrow(() -> ApiException.badRequest("Version " + input.versionNumber() + " does not exist."));
        if (!"PUBLISHED".equals(version.status())) {
            throw ApiException.badRequest("Version " + input.versionNumber() + " is not published.");
        }
        return automation;
    }

    // ------------------------------------------------------------------------------------------
    // Items
    // ------------------------------------------------------------------------------------------

    @Transactional
    public ItemView addItem(UUID queueId, String reference, Object payload, Integer priority) {
        CurrentUser user = currentUser.get();
        QueueRow queue = readable(queueId);
        access.require(Permission.QUEUE_MANAGE, queue.workspaceId());
        if ("ARCHIVED".equals(queue.status())) {
            throw ApiException.conflict("The queue is archived.");
        }
        OffsetDateTime now = lifecycle.now();
        String ref = reference == null || reference.isBlank() ? null : reference.strip();
        Optional<UUID> id = jdbc.sql("""
                        insert into work_item (tenant_id, queue_id, reference, payload, priority, created_at, created_by,
                                               updated_at)
                        values (:t, :q, :ref, cast(:p as jsonb), :prio, :now, :u, :now)
                        on conflict (queue_id, reference) where reference is not null do nothing
                        returning id""")
                .param("t", TenantContext.require()).param("q", queueId).param("ref", ref)
                .param("p", json.write(payload)).param("prio", priority == null ? 50 : Math.clamp(priority, 0, 100))
                .param("now", now).param("u", user.id()).query(UUID.class).optional();
        if (id.isEmpty()) {
            throw ApiException.conflict("An item with reference '" + ref + "' is already in this queue.")
                    .with("duplicateReference", ref);
        }
        event(id.get(), "ADDED", null, "NEW", null, ref == null ? "" : "Reference " + ref, user.actor(), now);
        tasks.requestBy(Kind.DISPATCH_QUEUE, queue.tenantId(), queueId, now, 60);
        return item(id.get());
    }

    @Transactional(readOnly = true)
    public PageResponse<ItemView> items(UUID queueId, List<String> statuses, int page, int size) {
        readable(queueId);
        int safeSize = PageResponse.safeSize(size);
        int safePage = PageResponse.safePage(page);
        String filter = statuses == null || statuses.isEmpty() ? "" : " and status in (:st)";
        Map<String, Object> params = new LinkedHashMap<>();
        params.put("t", TenantContext.require());
        params.put("q", queueId);
        if (!filter.isEmpty()) {
            params.put("st", statuses);
        }
        long total = jdbc.sql("select count(*) from work_item where tenant_id = :t and queue_id = :q" + filter)
                .params(params).query(Long.class).single();
        List<ItemView> items = jdbc.sql("select " + ITEM_COLUMNS + " from work_item where tenant_id = :t and queue_id = :q"
                        + filter + " order by created_at desc, id desc limit :limit offset :offset")
                .params(params).param("limit", safeSize).param("offset", (long) safePage * safeSize)
                .query((rs, i) -> itemView(rs)).list();
        return new PageResponse<>(items, safePage, safeSize, total);
    }

    @Transactional(readOnly = true)
    public ItemDetail itemDetail(UUID itemId) {
        ItemView item = item(itemId);
        readable(item.queueId());
        List<ItemEventView> events = jdbc.sql("""
                        select event, from_status, to_status, execution_id, detail, actor_label, occurred_at
                          from work_item_event where tenant_id = :t and work_item_id = :i order by occurred_at, id""")
                .param("t", TenantContext.require()).param("i", itemId)
                .query((rs, i) -> new ItemEventView(rs.getString("event"), rs.getString("from_status"),
                        rs.getString("to_status"), rs.getObject("execution_id", UUID.class), rs.getString("detail"),
                        rs.getString("actor_label"), rs.getObject("occurred_at", OffsetDateTime.class)))
                .list();
        return new ItemDetail(item, events);
    }

    /** Puts a failed, dead-lettered or cancelled item back in the queue with a fresh attempt budget. */
    @Transactional
    public ItemView requeue(UUID itemId) {
        CurrentUser user = currentUser.get();
        ItemView item = lockItem(itemId);
        QueueRow queue = readable(item.queueId());
        access.require(Permission.QUEUE_MANAGE, queue.workspaceId());
        if (!List.of("FAILED", "DEAD_LETTER", "CANCELLED").contains(item.status())) {
            throw ApiException.conflict("Only failed, dead-lettered or cancelled items can be requeued.");
        }
        OffsetDateTime now = lifecycle.now();
        jdbc.sql("""
                        update work_item set status = 'NEW', attempts = 0, next_attempt_at = null, execution_id = null,
                               updated_at = :now, version = version + 1 where id = :id""")
                .param("now", now).param("id", itemId).update();
        event(itemId, "REQUEUED", item.status(), "NEW", null, "Requeued by " + user.email(), user.actor(), now);
        audit.record(user.actor(), "WORK_ITEM_REQUEUED", "work_item", itemId, Map.of("queueId", queue.id().toString()));
        tasks.requestBy(Kind.DISPATCH_QUEUE, queue.tenantId(), queue.id(), now, 60);
        return item(itemId);
    }

    /** Cancels a waiting item, or an item in progress together with its execution. */
    @Transactional
    public ItemView cancelItem(UUID itemId) {
        CurrentUser user = currentUser.get();
        ItemView item = lockItem(itemId);
        QueueRow queue = readable(item.queueId());
        access.require(Permission.QUEUE_MANAGE, queue.workspaceId());
        OffsetDateTime now = lifecycle.now();
        switch (item.status()) {
            case "NEW", "RETRY_PENDING" -> {
                jdbc.sql("""
                                update work_item set status = 'CANCELLED', next_attempt_at = null, updated_at = :now,
                                       version = version + 1 where id = :id""")
                        .param("now", now).param("id", itemId).update();
                event(itemId, "CANCELLED", item.status(), "CANCELLED", null, "Cancelled by " + user.email(),
                        user.actor(), now);
            }
            case "IN_PROGRESS" -> {
                access.require(Permission.EXECUTION_MANAGE, queue.workspaceId());
                ExecutionRow e = lifecycle.lock(item.executionId()).orElseThrow();
                if (!e.status().terminal()) {
                    String why = "Work item cancelled by " + user.email();
                    // The finished-event listener records the item as CANCELLED.
                    lifecycle.finish(e, ExecutionStatus.CANCELLED, null, ExecutionLifecycle.error("Cancelled", why, null),
                            why, user.actor());
                }
            }
            default -> throw ApiException.conflict("The item has already ended (" + item.status() + ").");
        }
        audit.record(user.actor(), "WORK_ITEM_CANCELLED", "work_item", itemId, Map.of("queueId", queue.id().toString()));
        return item(itemId);
    }

    // ------------------------------------------------------------------------------------------
    // Engine side
    // ------------------------------------------------------------------------------------------

    /** Starts executions for ready items while the queue has free capacity. Called by the engine. */
    @Transactional
    void dispatch(UUID queueId) {
        Optional<QueueRow> locked = jdbc.sql("select " + QUEUE_COLUMNS + " from work_queue where tenant_id = :t and id = :id"
                        + " for update")
                .param("t", TenantContext.require()).param("id", queueId).query(QueueRow.class).optional();
        // This run consumes the request; requests made from now on create a new task (they wait for our commit).
        tasks.cancel(Kind.DISPATCH_QUEUE, queueId);
        if (locked.isEmpty() || !"ACTIVE".equals(locked.get().status())) {
            return;
        }
        QueueRow queue = locked.get();
        OffsetDateTime now = lifecycle.now();
        long inProgress = jdbc.sql("select count(*) from work_item where tenant_id = :t and queue_id = :q"
                        + " and status = 'IN_PROGRESS'")
                .param("t", queue.tenantId()).param("q", queue.id()).query(Long.class).single();
        long free = queue.maxConcurrency() - inProgress;
        if (free > 0) {
            List<ItemView> ready = jdbc.sql("select " + ITEM_COLUMNS + " from work_item where tenant_id = :t and queue_id = :q"
                            + " and (status = 'NEW' or (status = 'RETRY_PENDING' and next_attempt_at <= :now))"
                            + " order by priority desc, created_at, id limit :n for update skip locked")
                    .param("t", queue.tenantId()).param("q", queue.id()).param("now", now).param("n", free)
                    .query((rs, i) -> itemView(rs)).list();
            for (ItemView item : ready) {
                start(queue, item, now);
            }
        }
        Optional<OffsetDateTime> nextRetry = jdbc.sql("""
                        select min(next_attempt_at) from work_item
                         where tenant_id = :t and queue_id = :q and status = 'RETRY_PENDING'""")
                .param("t", queue.tenantId()).param("q", queue.id()).query(OffsetDateTime.class).optional();
        nextRetry.filter(at -> at.isAfter(now))
                .ifPresent(at -> tasks.requestBy(Kind.DISPATCH_QUEUE, queue.tenantId(), queue.id(), at, 60));
    }

    private void start(QueueRow queue, ItemView item, OffsetDateTime now) {
        int attempt = item.attempts() + 1;
        Actor engine = ExecutionLifecycle.ENGINE;
        jdbc.sql("""
                        update work_item set status = 'IN_PROGRESS', attempts = :a, next_attempt_at = null, updated_at = :now,
                               version = version + 1 where id = :id""")
                .param("a", attempt).param("now", now).param("id", item.id()).update();
        event(item.id(), "STARTED", item.status(), "IN_PROGRESS", null, "Attempt " + attempt, engine, now);
        Map<String, Object> inputs = new LinkedHashMap<>();
        inputs.put(queue.itemArgument(), item.payload());
        ExecutionFactory.Created created = factory.create(new ExecutionFactory.Request(queue.automationId(),
                queue.versionNumber(), queue.environmentId(), inputs, item.priority(), TriggerType.QUEUE, null,
                "queue:" + item.id() + ":" + attempt, item.id(), null, 0, queue.ownerUserId(), null, engine));
        // If the execution already ended in validation, the finished listener has recorded the outcome.
        jdbc.sql("update work_item set execution_id = :e where id = :id")
                .param("e", created.execution().id()).param("id", item.id()).update();
    }

    /** Records the outcome of an item's execution, in the transaction that ended the execution. */
    @EventListener
    @Transactional(propagation = Propagation.MANDATORY)
    void on(ExecutionFinishedEvent event) {
        record Link(UUID workItemId, String errorCode, String outputs) {
        }
        Optional<Link> link = jdbc.sql("""
                        select work_item_id, error->>'code' as error_code, outputs::text as outputs from execution
                         where tenant_id = :t and id = :id and work_item_id is not null""")
                .param("t", event.tenantId()).param("id", event.executionId()).query(Link.class).optional();
        if (link.isEmpty()) {
            return;
        }
        ItemView item = lockItem(link.get().workItemId());
        if (!"IN_PROGRESS".equals(item.status())) {
            return;
        }
        QueueRow queue = jdbc.sql("select " + QUEUE_COLUMNS + " from work_queue where tenant_id = :t and id = :id")
                .param("t", event.tenantId()).param("id", item.queueId()).query(QueueRow.class).single();
        OffsetDateTime now = lifecycle.now();
        String code = link.get().errorCode() == null ? "" : link.get().errorCode();
        Map<String, Object> error = event.status() == ExecutionStatus.SUCCEEDED ? null
                : ExecutionLifecycle.error(code.isEmpty() ? event.status().name() : code,
                event.errorMessage() == null ? event.status().name() : event.errorMessage(), null);
        String to;
        OffsetDateTime retryAt = null;
        String detail;
        switch (event.status()) {
            case SUCCEEDED -> {
                to = "SUCCEEDED";
                detail = "Execution succeeded";
            }
            case CANCELLED -> {
                to = "CANCELLED";
                detail = "Execution cancelled";
            }
            case NEEDS_REVIEW, UNKNOWN -> {
                to = "DEAD_LETTER";
                detail = "Execution ended " + event.status() + "; needs a person";
            }
            default -> {
                boolean business = code.startsWith("Business") || "ValidationFailed".equals(code);
                if (business) {
                    to = "FAILED";
                    detail = code + " is not retried";
                } else if (item.attempts() < queue.maxAttempts()) {
                    to = "RETRY_PENDING";
                    double delay = queue.retryInitialSeconds()
                            * Math.pow(queue.retryBackoff().doubleValue(), item.attempts() - 1);
                    retryAt = now.plusSeconds((long) Math.min(delay, 7 * 86_400));
                    detail = "Attempt " + item.attempts() + " of " + queue.maxAttempts() + " failed (" + code
                            + "); retry at " + retryAt;
                } else {
                    to = "DEAD_LETTER";
                    detail = "All " + queue.maxAttempts() + " attempts failed (" + code + ")";
                }
            }
        }
        jdbc.sql("""
                        update work_item set status = :s, next_attempt_at = :retry, result = cast(:r as jsonb),
                               last_error = coalesce(cast(:err as jsonb), last_error), updated_at = :now,
                               version = version + 1
                         where id = :id""")
                .param("s", to).param("retry", retryAt)
                .param("r", "SUCCEEDED".equals(to) ? link.get().outputs() : null)
                .param("err", error == null ? null : json.write(error)).param("now", now).param("id", item.id()).update();
        event(item.id(), "OUTCOME", "IN_PROGRESS", to, event.executionId(), detail, ExecutionLifecycle.ENGINE, now);
        // A slot is free; dispatch also schedules itself for the next retry time.
        tasks.requestBy(Kind.DISPATCH_QUEUE, event.tenantId(), queue.id(), now, 60);
    }

    // ------------------------------------------------------------------------------------------

    private QueueRow readable(UUID queueId) {
        QueueRow q = jdbc.sql("select " + QUEUE_COLUMNS + " from work_queue where tenant_id = :t and id = :id")
                .param("t", TenantContext.require()).param("id", queueId).query(QueueRow.class).optional()
                .orElseThrow(() -> ApiException.notFound("Queue"));
        if (!access.has(Permission.QUEUE_READ, q.workspaceId())) {
            throw ApiException.notFound("Queue");
        }
        return q;
    }

    private ItemView item(UUID itemId) {
        return jdbc.sql("select " + ITEM_COLUMNS + " from work_item where tenant_id = :t and id = :id")
                .param("t", TenantContext.require()).param("id", itemId).query((rs, i) -> itemView(rs)).optional()
                .orElseThrow(() -> ApiException.notFound("Work item"));
    }

    private ItemView lockItem(UUID itemId) {
        return jdbc.sql("select " + ITEM_COLUMNS + " from work_item where tenant_id = :t and id = :id for update")
                .param("t", TenantContext.require()).param("id", itemId).query((rs, i) -> itemView(rs)).optional()
                .orElseThrow(() -> ApiException.notFound("Work item"));
    }

    private ItemView itemView(java.sql.ResultSet rs) throws java.sql.SQLException {
        return new ItemView(rs.getObject("id", UUID.class), rs.getObject("queue_id", UUID.class), rs.getString("reference"),
                json.value(rs.getString("payload")), rs.getInt("priority"), rs.getString("status"), rs.getInt("attempts"),
                rs.getObject("next_attempt_at", OffsetDateTime.class), rs.getObject("execution_id", UUID.class),
                json.value(rs.getString("result")), json.value(rs.getString("last_error")),
                rs.getObject("created_at", OffsetDateTime.class), rs.getObject("updated_at", OffsetDateTime.class),
                rs.getLong("version"));
    }

    private void event(UUID itemId, String event, String from, String to, UUID executionId, String detail, Actor actor,
                       OffsetDateTime at) {
        jdbc.sql("""
                        insert into work_item_event (tenant_id, work_item_id, event, from_status, to_status, execution_id,
                                                     detail, actor_user_id, actor_label, occurred_at)
                        values (:t, :i, :ev, :from, :to, :e, :d, :uid, :label, :at)""")
                .param("t", TenantContext.require()).param("i", itemId).param("ev", event).param("from", from)
                .param("to", to).param("e", executionId).param("d", detail == null ? "" : detail)
                .param("uid", actor.userId()).param("label", actor.label()).param("at", at).update();
    }

    private List<QueueView> views(List<QueueRow> rows) {
        Set<UUID> automationIds = new HashSet<>();
        rows.forEach(r -> automationIds.add(r.automationId()));
        Map<UUID, String> names = directory.automationNames(automationIds);
        List<QueueView> out = new ArrayList<>();
        for (QueueRow q : rows) {
            Map<String, Long> counts = new LinkedHashMap<>();
            for (String s : List.of("NEW", "IN_PROGRESS", "RETRY_PENDING", "SUCCEEDED", "FAILED", "DEAD_LETTER",
                    "CANCELLED")) {
                counts.put(s, 0L);
            }
            jdbc.sql("select status, count(*) as n from work_item where tenant_id = :t and queue_id = :q group by status")
                    .param("t", q.tenantId()).param("q", q.id())
                    .query((rs, i) -> counts.put(rs.getString("status"), rs.getLong("n"))).list();
            out.add(new QueueView(q.id(), q.workspaceId(), q.name(), q.description(), q.automationId(),
                    names.getOrDefault(q.automationId(), "Automation"), q.versionNumber(), q.environmentId(),
                    q.itemArgument(), q.maxConcurrency(), q.maxAttempts(), q.retryInitialSeconds(), q.retryBackoff(),
                    q.status(), q.ownerUserId(), q.createdAt(), q.updatedAt(), q.version(), counts));
        }
        return out;
    }
}
