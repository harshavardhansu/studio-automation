package com.studioautomation.platform.workforce.internal;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.security.SecureRandom;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.time.Clock;
import java.time.Duration;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.util.Arrays;
import java.util.Base64;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.UUID;
import java.util.regex.Pattern;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.security.core.Authentication;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.transaction.support.TransactionTemplate;
import tools.jackson.databind.json.JsonMapper;

import com.studioautomation.platform.identity.AccessControl;
import com.studioautomation.platform.identity.CurrentUser;
import com.studioautomation.platform.identity.CurrentUserProvider;
import com.studioautomation.platform.identity.Permission;
import com.studioautomation.platform.shared.audit.AuditPublisher;
import com.studioautomation.platform.shared.audit.AuditPublisher.Actor;
import com.studioautomation.platform.shared.tenant.TenantContext;
import com.studioautomation.platform.shared.web.ApiException;
import com.studioautomation.platform.workforce.WorkerPrincipal;
import com.studioautomation.platform.workforce.WorkerRegistry;

/**
 * Workers (ADR-0007): management by tenant administrators, registration with one-time keys,
 * authentication of worker requests, heartbeats, and automatic quarantine.
 *
 * <p>Only SHA-256 hashes of registration keys and worker secrets are stored. Both are 256-bit
 * random values, so a fast hash is sufficient.
 */
@Service
public class WorkerService implements WorkerRegistry {

    static final String AUTH_SCHEME = "Worker ";
    static final int QUARANTINE_AFTER_FAILURES = 3;
    static final Duration REGISTRATION_KEY_VALIDITY = Duration.ofHours(1);
    private static final Pattern POOL = Pattern.compile("^[a-z0-9][a-z0-9-]{0,39}$");
    private static final Pattern CAPABILITY = Pattern.compile("^[a-z][a-z0-9:-]{0,39}$");
    private static final Pattern VERSION = Pattern.compile("^\\d+\\.\\d+\\.\\d+([-.+][A-Za-z0-9.-]+)?$");
    private static final SecureRandom RANDOM = new SecureRandom();

    private final JdbcClient jdbc;
    private final Clock clock;
    private final AccessControl access;
    private final CurrentUserProvider currentUser;
    private final AuditPublisher audit;
    private final JsonMapper mapper;
    private final TransactionTemplate tx;
    private final Duration offlineAfter;
    private final String minimumAgentVersion;

    WorkerService(JdbcClient jdbc, Clock clock, AccessControl access, CurrentUserProvider currentUser,
                  AuditPublisher audit, JsonMapper mapper, PlatformTransactionManager transactionManager,
                  @Value("${studio.workforce.offline-after:45s}") Duration offlineAfter,
                  @Value("${studio.workforce.minimum-agent-version:0.1.0}") String minimumAgentVersion) {
        this.jdbc = jdbc;
        this.clock = clock;
        this.access = access;
        this.currentUser = currentUser;
        this.audit = audit;
        this.mapper = mapper;
        this.tx = new TransactionTemplate(transactionManager);
        this.offlineAfter = offlineAfter;
        this.minimumAgentVersion = minimumAgentVersion;
    }

    // ------------------------------------------------------------------------------------------
    // Views
    // ------------------------------------------------------------------------------------------

    public record WorkerView(UUID id, String name, String description, String pool, String registration, String state,
                             boolean maintenance, boolean quarantined, String quarantineReason, int consecutiveFailures,
                             List<String> capabilities, String agentVersion, String os, String hostName,
                             String sessionType, int slots, OffsetDateTime registeredAt, OffsetDateTime heartbeatAt,
                             OffsetDateTime createdAt, OffsetDateTime updatedAt, long version) {
    }

    public record CreatedWorker(WorkerView worker, String registrationKey, OffsetDateTime registrationKeyExpiresAt) {
    }

    public record WorkerEventView(UUID id, String event, String message, Map<String, Object> details, String actor,
                                  OffsetDateTime occurredAt) {
    }

    public record WorkerInput(String name, String description, String pool) {
    }

    private static final String COLUMNS = """
            id, name, description, pool, status, maintenance, quarantined, quarantine_reason, consecutive_failures,
            array_to_string(capabilities, ',') as capabilities, agent_version, os, host_name, session_type, slots,
            registered_at, heartbeat_at, created_at, updated_at, version""";

    private WorkerView view(ResultSet rs) throws SQLException {
        String caps = rs.getString("capabilities");
        String status = rs.getString("status");
        boolean maintenance = rs.getBoolean("maintenance");
        boolean quarantined = rs.getBoolean("quarantined");
        OffsetDateTime heartbeat = rs.getObject("heartbeat_at", OffsetDateTime.class);
        String state;
        if (!"ACTIVE".equals(status)) {
            state = status;
        } else if (quarantined) {
            state = "QUARANTINED";
        } else if (!online(heartbeat)) {
            state = "OFFLINE";
        } else if (maintenance) {
            state = "MAINTENANCE";
        } else {
            state = "ONLINE";
        }
        return new WorkerView(rs.getObject("id", UUID.class), rs.getString("name"), rs.getString("description"),
                rs.getString("pool"), status, state, maintenance, quarantined, rs.getString("quarantine_reason"),
                rs.getInt("consecutive_failures"),
                caps == null || caps.isBlank() ? List.of() : List.of(caps.split(",")), rs.getString("agent_version"),
                rs.getString("os"), rs.getString("host_name"), rs.getString("session_type"), rs.getInt("slots"),
                rs.getObject("registered_at", OffsetDateTime.class), heartbeat,
                rs.getObject("created_at", OffsetDateTime.class), rs.getObject("updated_at", OffsetDateTime.class),
                rs.getLong("version"));
    }

    private boolean online(OffsetDateTime heartbeat) {
        return heartbeat != null && heartbeat.isAfter(now().minus(offlineAfter));
    }

    private OffsetDateTime now() {
        return OffsetDateTime.ofInstant(clock.instant(), ZoneOffset.UTC);
    }

    private Optional<WorkerView> find(UUID id) {
        return jdbc.sql("select " + COLUMNS + " from worker where tenant_id = :t and id = :id")
                .param("t", TenantContext.require()).param("id", id).query((rs, i) -> view(rs)).optional();
    }

    private WorkerView require(UUID id) {
        return find(id).orElseThrow(() -> ApiException.notFound("Worker"));
    }

    // ------------------------------------------------------------------------------------------
    // Management (tenant members)
    // ------------------------------------------------------------------------------------------

    @Transactional(readOnly = true)
    public List<WorkerView> list() {
        access.require(Permission.WORKER_READ);
        return jdbc.sql("select " + COLUMNS + " from worker where tenant_id = :t order by name")
                .param("t", TenantContext.require()).query((rs, i) -> view(rs)).list();
    }

    @Transactional(readOnly = true)
    public WorkerView get(UUID id) {
        access.require(Permission.WORKER_READ);
        return require(id);
    }

    @Transactional(readOnly = true)
    public List<WorkerEventView> events(UUID id, int limit) {
        access.require(Permission.WORKER_READ);
        require(id);
        return jdbc.sql("""
                        select id, event, message, details::text as details, actor_label, occurred_at from worker_event
                         where tenant_id = :t and worker_id = :w order by occurred_at desc, id desc limit :l""")
                .param("t", TenantContext.require()).param("w", id).param("l", Math.clamp(limit, 1, 500))
                .query((rs, i) -> new WorkerEventView(rs.getObject("id", UUID.class), rs.getString("event"),
                        rs.getString("message"), readMap(rs.getString("details")), rs.getString("actor_label"),
                        rs.getObject("occurred_at", OffsetDateTime.class)))
                .list();
    }

    @Transactional
    public CreatedWorker create(WorkerInput input) {
        access.require(Permission.WORKER_MANAGE);
        CurrentUser user = currentUser.get();
        WorkerInput in = clean(input);
        UUID tenant = TenantContext.require();
        if (nameTaken(in.name(), null)) {
            throw ApiException.conflict("A worker named '" + in.name() + "' already exists.");
        }
        OffsetDateTime now = now();
        UUID id = jdbc.sql("""
                        insert into worker (tenant_id, name, description, pool, status, created_by, created_at, updated_at)
                        values (:t, :n, :d, :p, 'PENDING_REGISTRATION', :u, :now, :now) returning id""")
                .param("t", tenant).param("n", in.name()).param("d", in.description()).param("p", in.pool())
                .param("u", user.id()).param("now", now).query(UUID.class).single();
        String key = "wrk_reg_" + randomToken();
        jdbc.sql("""
                        insert into worker_credential (worker_id, tenant_id, registration_key_hash, registration_expires_at,
                                                       updated_at)
                        values (:w, :t, :h, :exp, :now)""")
                .param("w", id).param("t", tenant).param("h", sha256(key)).param("exp", now.plus(REGISTRATION_KEY_VALIDITY))
                .param("now", now).update();
        event(id, "CREATED", "Created by " + user.email(), Map.of("pool", in.pool()), user.email());
        audit.record(user.actor(), "WORKER_CREATED", "worker", id, Map.of("name", in.name(), "pool", in.pool()));
        return new CreatedWorker(require(id), key, now.plus(REGISTRATION_KEY_VALIDITY));
    }

    @Transactional
    public CreatedWorker issueRegistrationKey(UUID id) {
        access.require(Permission.WORKER_MANAGE);
        CurrentUser user = currentUser.get();
        WorkerView worker = require(id);
        if ("REVOKED".equals(worker.registration())) {
            throw ApiException.conflict("The worker is revoked. Create a new worker instead.");
        }
        OffsetDateTime now = now();
        String key = "wrk_reg_" + randomToken();
        jdbc.sql("""
                        update worker_credential set registration_key_hash = :h, registration_expires_at = :exp,
                               updated_at = :now
                         where worker_id = :w""")
                .param("h", sha256(key)).param("exp", now.plus(REGISTRATION_KEY_VALIDITY)).param("now", now)
                .param("w", id).update();
        event(id, "REGISTRATION_KEY_ISSUED", "New registration key issued by " + user.email(), Map.of(), user.email());
        audit.record(user.actor(), "WORKER_REGISTRATION_KEY_ISSUED", "worker", id, Map.of("name", worker.name()));
        return new CreatedWorker(worker, key, now.plus(REGISTRATION_KEY_VALIDITY));
    }

    @Transactional
    public WorkerView update(UUID id, WorkerInput input, long version) {
        access.require(Permission.WORKER_MANAGE);
        CurrentUser user = currentUser.get();
        WorkerView before = require(id);
        WorkerInput in = clean(input);
        if (nameTaken(in.name(), id)) {
            throw ApiException.conflict("A worker named '" + in.name() + "' already exists.");
        }
        int updated = jdbc.sql("""
                        update worker set name = :n, description = :d, pool = :p, updated_at = :now, version = version + 1
                         where tenant_id = :t and id = :id and version = :v""")
                .param("n", in.name()).param("d", in.description()).param("p", in.pool()).param("now", now())
                .param("t", TenantContext.require()).param("id", id).param("v", version).update();
        if (updated == 0) {
            throw ApiException.staleVersion("The worker");
        }
        Map<String, Object> details = new LinkedHashMap<>();
        details.put("before", Map.of("name", before.name(), "pool", before.pool()));
        details.put("after", Map.of("name", in.name(), "pool", in.pool()));
        event(id, "UPDATED", "Updated by " + user.email(), details, user.email());
        audit.record(user.actor(), "WORKER_UPDATED", "worker", id, details);
        return require(id);
    }

    @Transactional
    public WorkerView setMaintenance(UUID id, boolean enabled) {
        access.require(Permission.WORKER_MANAGE);
        CurrentUser user = currentUser.get();
        WorkerView w = require(id);
        if (w.maintenance() == enabled) {
            return w;
        }
        change(id, "maintenance = :b", Map.of("b", enabled));
        event(id, enabled ? "MAINTENANCE_ON" : "MAINTENANCE_OFF", (enabled ? "Maintenance started by " :
                "Maintenance ended by ") + user.email(), Map.of(), user.email());
        audit.record(user.actor(), enabled ? "WORKER_MAINTENANCE_ON" : "WORKER_MAINTENANCE_OFF", "worker", id,
                Map.of("name", w.name()));
        return require(id);
    }

    @Transactional
    public WorkerView quarantine(UUID id, String reason) {
        access.require(Permission.WORKER_MANAGE);
        CurrentUser user = currentUser.get();
        WorkerView w = require(id);
        String why = reason == null || reason.isBlank() ? "Quarantined by " + user.email() : reason.strip();
        if (why.length() > 1000) {
            throw ApiException.badRequest("The reason may be at most 1000 characters.");
        }
        change(id, "quarantined = true, quarantine_reason = :r", Map.of("r", why));
        event(id, "QUARANTINED", why, Map.of(), user.email());
        audit.record(user.actor(), "WORKER_QUARANTINED", "worker", id, Map.of("name", w.name(), "reason", why));
        return require(id);
    }

    @Transactional
    public WorkerView release(UUID id) {
        access.require(Permission.WORKER_MANAGE);
        CurrentUser user = currentUser.get();
        WorkerView w = require(id);
        if (!w.quarantined()) {
            return w;
        }
        change(id, "quarantined = false, quarantine_reason = null, consecutive_failures = 0", Map.of());
        event(id, "RELEASED", "Released from quarantine by " + user.email(), Map.of(), user.email());
        audit.record(user.actor(), "WORKER_RELEASED", "worker", id, Map.of("name", w.name()));
        return require(id);
    }

    @Transactional
    public WorkerView revoke(UUID id) {
        access.require(Permission.WORKER_MANAGE);
        CurrentUser user = currentUser.get();
        WorkerView w = require(id);
        if ("REVOKED".equals(w.registration())) {
            return w;
        }
        OffsetDateTime now = now();
        change(id, "status = 'REVOKED'", Map.of());
        jdbc.sql("""
                        update worker_credential set revoked_at = :now, secret_hash = null, registration_key_hash = null,
                               registration_expires_at = null, updated_at = :now
                         where worker_id = :w""")
                .param("now", now).param("w", id).update();
        event(id, "REVOKED", "Credentials revoked by " + user.email(), Map.of(), user.email());
        audit.record(user.actor(), "WORKER_REVOKED", "worker", id, Map.of("name", w.name()));
        return require(id);
    }

    private void change(UUID id, String set, Map<String, Object> params) {
        var spec = jdbc.sql("update worker set " + set + ", updated_at = :now, version = version + 1"
                        + " where tenant_id = :t and id = :id")
                .param("now", now()).param("t", TenantContext.require()).param("id", id);
        for (var e : params.entrySet()) {
            spec = spec.param(e.getKey(), e.getValue());
        }
        spec.update();
    }

    private boolean nameTaken(String name, UUID except) {
        return jdbc.sql("select count(*) from worker where tenant_id = :t and lower(name) = lower(:n) and id <> :id")
                .param("t", TenantContext.require()).param("n", name)
                .param("id", except == null ? new UUID(0, 0) : except).query(Long.class).single() > 0;
    }

    private static WorkerInput clean(WorkerInput input) {
        if (input == null || input.name() == null || input.name().isBlank()) {
            throw ApiException.badRequest("name is required.");
        }
        String name = input.name().strip();
        if (name.length() > 100) {
            throw ApiException.badRequest("name may be at most 100 characters.");
        }
        String description = input.description() == null ? "" : input.description().strip();
        if (description.length() > 2000) {
            throw ApiException.badRequest("description may be at most 2000 characters.");
        }
        String pool = input.pool() == null || input.pool().isBlank() ? "default" : input.pool().strip();
        if (!POOL.matcher(pool).matches()) {
            throw ApiException.badRequest("pool must be 1-40 lowercase letters, digits or '-', starting with a letter"
                    + " or digit.");
        }
        return new WorkerInput(name, description, pool);
    }

    // ------------------------------------------------------------------------------------------
    // Registration and authentication (worker program)
    // ------------------------------------------------------------------------------------------

    public record Registration(UUID workerId, UUID tenantId, String name, String pool, String secret) {
    }

    private record Credential(UUID workerId, UUID tenantId, String secretHash, OffsetDateTime revokedAt) {
    }

    /** Exchanges a one-time registration key for the worker's secret. */
    public Registration register(String key, AgentReport report) {
        if (key == null || key.isBlank() || key.length() > 200) {
            throw unauthorized("The registration key is missing or invalid.");
        }
        OffsetDateTime now = now();
        Credential credential = jdbc.sql("""
                        select worker_id, tenant_id, secret_hash, revoked_at from worker_credential
                         where registration_key_hash = :h and registration_expires_at > :now and revoked_at is null""")
                .param("h", sha256(key.strip())).param("now", now).query(Credential.class).optional()
                .orElseThrow(() -> unauthorized("The registration key is invalid, already used or expired."));
        AgentReport clean = cleanReport(report);
        return TenantContext.callAs(credential.tenantId(), () -> tx.execute(status -> {
            String secret = "wrk_" + randomToken();
            int used = jdbc.sql("""
                            update worker_credential set secret_hash = :s, registration_key_hash = null,
                                   registration_expires_at = null, updated_at = :now
                             where worker_id = :w and registration_key_hash = :h""")
                    .param("s", sha256(secret)).param("now", now).param("w", credential.workerId())
                    .param("h", sha256(key.strip())).update();
            if (used == 0) {
                throw unauthorized("The registration key was used by another request.");
            }
            jdbc.sql("""
                            update worker set status = 'ACTIVE', registered_at = :now, updated_at = :now,
                                   version = version + 1
                             where tenant_id = :t and id = :id and status <> 'REVOKED'""")
                    .param("now", now).param("t", credential.tenantId()).param("id", credential.workerId()).update();
            WorkerView w = require(credential.workerId());
            WorkerPrincipal principal = new WorkerPrincipal(w.id(), credential.tenantId(), w.name(), w.pool());
            report(principal, clean, now);
            event(w.id(), "REGISTERED", "Registered from " + clean.hostName() + " (" + clean.os() + "), agent "
                    + clean.agentVersion(), Map.of("capabilities", clean.capabilities()), principal.label());
            audit.record(new Actor(null, principal.label()), "WORKER_REGISTERED", "worker", w.id(),
                    Map.of("hostName", clean.hostName(), "agentVersion", clean.agentVersion()));
            return new Registration(w.id(), credential.tenantId(), w.name(), w.pool(), secret);
        }));
    }

    /** Authenticates {@code Authorization: Worker <workerId>.<secret>}; empty when invalid. */
    Optional<WorkerPrincipal> authenticate(String header) {
        if (header == null || !header.startsWith(AUTH_SCHEME)) {
            return Optional.empty();
        }
        String token = header.substring(AUTH_SCHEME.length()).strip();
        int dot = token.indexOf('.');
        if (dot <= 0 || token.length() > 300) {
            return Optional.empty();
        }
        UUID workerId;
        try {
            workerId = UUID.fromString(token.substring(0, dot));
        } catch (IllegalArgumentException e) {
            return Optional.empty();
        }
        String secret = token.substring(dot + 1);
        Optional<Credential> credential = jdbc.sql("""
                        select worker_id, tenant_id, secret_hash, revoked_at from worker_credential where worker_id = :w""")
                .param("w", workerId).query(Credential.class).optional();
        if (credential.isEmpty() || credential.get().secretHash() == null || credential.get().revokedAt() != null
                || !MessageDigest.isEqual(sha256(secret).getBytes(StandardCharsets.US_ASCII),
                credential.get().secretHash().getBytes(StandardCharsets.US_ASCII))) {
            return Optional.empty();
        }
        UUID tenant = credential.get().tenantId();
        return TenantContext.callAs(tenant, () -> tx.execute(s -> jdbc.sql("""
                        select id, name, pool from worker where tenant_id = :t and id = :id and status = 'ACTIVE'""")
                .param("t", tenant).param("id", workerId)
                .query((rs, i) -> new WorkerPrincipal(rs.getObject("id", UUID.class), tenant, rs.getString("name"),
                        rs.getString("pool")))
                .optional()));
    }

    // ------------------------------------------------------------------------------------------
    // WorkerRegistry (engine side, in the worker's tenant context)
    // ------------------------------------------------------------------------------------------

    @Override
    public WorkerPrincipal current() {
        Authentication auth = SecurityContextHolder.getContext().getAuthentication();
        if (auth != null && auth.getPrincipal() instanceof WorkerPrincipal p) {
            return p;
        }
        throw unauthorized("Worker credentials are required.");
    }

    @Override
    @Transactional
    public WorkerState heartbeat(WorkerPrincipal worker, AgentReport report) {
        OffsetDateTime now = now();
        WorkerView before = require(worker.id());
        AgentReport clean = cleanReport(report);
        report(worker, clean, now);
        if (!online(before.heartbeatAt())) {
            event(worker.id(), "ONLINE", "Online from " + clean.hostName() + ", agent " + clean.agentVersion(),
                    Map.of("capabilities", clean.capabilities(), "sessionType", clean.sessionType()), worker.label());
        }
        return state(worker.id()).orElseThrow();
    }

    private void report(WorkerPrincipal worker, AgentReport r, OffsetDateTime now) {
        jdbc.sql("""
                        update worker set capabilities = string_to_array(:caps, ','), agent_version = :v, os = :os,
                               host_name = :host, session_type = :session, slots = :slots, heartbeat_at = :now
                         where tenant_id = :t and id = :id""")
                .param("caps", String.join(",", r.capabilities())).param("v", r.agentVersion()).param("os", r.os())
                .param("host", r.hostName()).param("session", r.sessionType()).param("slots", r.slots())
                .param("now", now).param("t", worker.tenantId()).param("id", worker.id()).update();
    }

    private AgentReport cleanReport(AgentReport report) {
        if (report == null) {
            throw ApiException.badRequest("The worker report is required.");
        }
        List<String> caps = report.capabilities() == null ? List.of() : report.capabilities().stream()
                .filter(c -> c != null && CAPABILITY.matcher(c).matches()).distinct().limit(32).toList();
        String version = report.agentVersion() == null ? "" : report.agentVersion().strip();
        if (!VERSION.matcher(version).matches()) {
            throw ApiException.badRequest("agentVersion must be a version such as 1.2.3.");
        }
        if (compareVersions(version, minimumAgentVersion) < 0) {
            throw new ApiException(HttpStatus.BAD_REQUEST, "agent-outdated", "Worker program outdated",
                    "Worker program " + version + " is older than the minimum supported version " + minimumAgentVersion
                            + ". Install a newer worker program.");
        }
        String session = "ATTENDED".equals(report.sessionType()) ? "ATTENDED" : "UNATTENDED";
        int slots = report.slots() == null ? 1 : Math.clamp(report.slots(), 1, 16);
        return new AgentReport(caps, version, truncate(report.os(), 200), truncate(report.hostName(), 200), session,
                slots);
    }

    static int compareVersions(String a, String b) {
        int[] x = Arrays.stream(a.split("[-+]")[0].split("\\.")).mapToInt(Integer::parseInt).toArray();
        int[] y = Arrays.stream(b.split("[-+]")[0].split("\\.")).mapToInt(Integer::parseInt).toArray();
        for (int i = 0; i < 3; i++) {
            int c = Integer.compare(i < x.length ? x[i] : 0, i < y.length ? y[i] : 0);
            if (c != 0) {
                return c;
            }
        }
        return 0;
    }

    @Override
    @Transactional(readOnly = true)
    public Optional<WorkerState> state(UUID workerId) {
        return find(workerId).map(w -> new WorkerState(w.id(), w.name(), w.pool(), w.capabilities(),
                "ATTENDED".equals(w.sessionType()), w.slots(), "ONLINE".equals(w.state())));
    }

    @Override
    @Transactional
    public void taskFinished(UUID workerId, UUID taskId, String outcome, boolean infrastructureFailure, String message) {
        UUID tenant = TenantContext.require();
        if (!infrastructureFailure) {
            jdbc.sql("update worker set consecutive_failures = 0 where tenant_id = :t and id = :id")
                    .param("t", tenant).param("id", workerId).update();
            return;
        }
        int failures = jdbc.sql("""
                        update worker set consecutive_failures = consecutive_failures + 1 where tenant_id = :t and id = :id
                        returning consecutive_failures""")
                .param("t", tenant).param("id", workerId).query(Integer.class).single();
        if (failures >= QUARANTINE_AFTER_FAILURES) {
            String reason = "Quarantined automatically after " + failures + " consecutive infrastructure failures. Last: "
                    + truncate(message, 500);
            int changed = jdbc.sql("""
                            update worker set quarantined = true, quarantine_reason = :r, updated_at = :now,
                                   version = version + 1
                             where tenant_id = :t and id = :id and not quarantined""")
                    .param("r", reason).param("now", now()).param("t", tenant).param("id", workerId).update();
            if (changed > 0) {
                event(workerId, "QUARANTINED", reason, Map.of("taskId", taskId.toString()), "engine");
                audit.record(new Actor(null, "engine"), "WORKER_QUARANTINED", "worker", workerId,
                        Map.of("reason", reason));
            }
        }
    }

    @Override
    public void event(UUID workerId, String event, String message, Map<String, Object> details, String actorLabel) {
        jdbc.sql("""
                        insert into worker_event (tenant_id, worker_id, event, message, details, actor_label, occurred_at)
                        values (:t, :w, :e, :m, cast(:d as jsonb), :a, :now)""")
                .param("t", TenantContext.require()).param("w", workerId).param("e", event)
                .param("m", truncate(message, 2000)).param("d", mapper.writeValueAsString(details == null ? Map.of() : details))
                .param("a", actorLabel).param("now", now()).update();
    }

    // ------------------------------------------------------------------------------------------
    // Helpers
    // ------------------------------------------------------------------------------------------

    private Map<String, Object> readMap(String text) {
        if (text == null) {
            return Map.of();
        }
        @SuppressWarnings("unchecked")
        Map<String, Object> map = mapper.readValue(text, Map.class);
        return map;
    }

    static ApiException unauthorized(String detail) {
        return new ApiException(HttpStatus.UNAUTHORIZED, "unauthorized", "Unauthorized", detail);
    }

    static String randomToken() {
        byte[] bytes = new byte[32];
        RANDOM.nextBytes(bytes);
        return Base64.getUrlEncoder().withoutPadding().encodeToString(bytes);
    }

    static String sha256(String value) {
        try {
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256")
                    .digest(value.getBytes(StandardCharsets.UTF_8)));
        } catch (NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }

    private static String truncate(String value, int max) {
        if (value == null) {
            return "";
        }
        String v = value.strip();
        return v.length() <= max ? v : v.substring(0, max);
    }
}
