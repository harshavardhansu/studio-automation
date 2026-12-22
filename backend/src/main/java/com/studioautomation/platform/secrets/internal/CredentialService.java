package com.studioautomation.platform.secrets.internal;

import java.sql.ResultSet;
import java.sql.SQLException;
import java.time.Clock;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import java.util.UUID;
import java.util.regex.Pattern;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.transaction.support.TransactionSynchronization;
import org.springframework.transaction.support.TransactionSynchronizationManager;

import com.studioautomation.platform.controlcenter.AutomationDirectory;
import com.studioautomation.platform.identity.AccessControl;
import com.studioautomation.platform.identity.CurrentUser;
import com.studioautomation.platform.identity.CurrentUserProvider;
import com.studioautomation.platform.identity.Permission;
import com.studioautomation.platform.secrets.CredentialDirectory;
import com.studioautomation.platform.shared.audit.AuditPublisher;
import com.studioautomation.platform.shared.audit.AuditPublisher.Actor;
import com.studioautomation.platform.shared.tenant.TenantContext;
import com.studioautomation.platform.shared.web.ApiException;

/**
 * Credentials (ADR-0008). The database holds metadata; values go to the {@link SecretStore} and
 * are never returned to users.
 */
@Service
public class CredentialService implements CredentialDirectory {

    private static final Logger log = LoggerFactory.getLogger(CredentialService.class);
    private static final Pattern NAME = Pattern.compile("^[A-Za-z_][A-Za-z0-9_]{0,63}$");
    private static final Pattern HEADER = Pattern.compile("^[A-Za-z0-9-]{1,100}$");
    private static final Pattern HOST = Pattern.compile(
            "^(\\*\\.)?[a-z0-9]([a-z0-9-]{0,62}[a-z0-9])?(\\.[a-z0-9]([a-z0-9-]{0,62}[a-z0-9])?)*$|^\\[?[0-9a-f:.]+]?$");
    private static final Set<String> RESERVED_HEADERS = Set.of("authorization", "cookie", "proxy-authorization", "host",
            "content-length", "content-type", "transfer-encoding", "connection");
    static final Map<String, List<String>> FIELDS = Map.of(
            "BEARER_TOKEN", List.of("token"),
            "API_KEY", List.of("key"),
            "BASIC", List.of("username", "password"));
    private static final int MAX_VALUE_LENGTH = 8192;

    private final JdbcClient jdbc;
    private final SecretStore store;
    private final Clock clock;
    private final AccessControl access;
    private final CurrentUserProvider currentUser;
    private final AuditPublisher audit;
    private final AutomationDirectory directory;

    CredentialService(JdbcClient jdbc, SecretStore store, Clock clock, AccessControl access,
                      CurrentUserProvider currentUser, AuditPublisher audit, AutomationDirectory directory) {
        this.jdbc = jdbc;
        this.store = store;
        this.clock = clock;
        this.access = access;
        this.currentUser = currentUser;
        this.audit = audit;
        this.directory = directory;
    }

    public record CredentialView(UUID id, String name, String description, String type, String headerName,
                                 UUID environmentId, String environmentName, List<String> allowedHosts,
                                 int valueVersion, OffsetDateTime createdAt, OffsetDateTime updatedAt,
                                 OffsetDateTime rotatedAt, OffsetDateTime lastUsedAt, long version) {
    }

    /** {@code values} is write-only: it is sent to the secret store and never stored or returned here. */
    public record CredentialInput(String name, String description, String type, String headerName, UUID environmentId,
                                  List<String> allowedHosts, Map<String, String> values) {
        @Override
        public String toString() {
            return "CredentialInput[" + name + ", " + type + ", values hidden]";
        }
    }

    public record CredentialUpdate(String description, List<String> allowedHosts, long version) {
    }

    public record StoreStatus(boolean configured, String kind) {
    }

    private static final String COLUMNS = """
            id, name, description, type, header_name, environment_id, array_to_string(allowed_hosts, ' ') as hosts,
            secret_path, secret_version, created_at, updated_at, rotated_at, last_used_at, version""";

    private record Row(CredentialView view, String secretPath) {
    }

    private Row row(ResultSet rs) throws SQLException {
        UUID env = rs.getObject("environment_id", UUID.class);
        CredentialView view = new CredentialView(rs.getObject("id", UUID.class), rs.getString("name"),
                rs.getString("description"), rs.getString("type"), rs.getString("header_name"), env, null,
                List.of(rs.getString("hosts").split(" ")), rs.getInt("secret_version"),
                rs.getObject("created_at", OffsetDateTime.class), rs.getObject("updated_at", OffsetDateTime.class),
                rs.getObject("rotated_at", OffsetDateTime.class), rs.getObject("last_used_at", OffsetDateTime.class),
                rs.getLong("version"));
        return new Row(view, rs.getString("secret_path"));
    }

    private List<CredentialView> named(List<CredentialView> views) {
        Set<UUID> envs = new LinkedHashSet<>();
        views.forEach(v -> {
            if (v.environmentId() != null) {
                envs.add(v.environmentId());
            }
        });
        Map<UUID, String> names = envs.isEmpty() ? Map.of() : directory.environmentNames(envs);
        return views.stream().map(v -> v.environmentId() == null ? v : new CredentialView(v.id(), v.name(),
                v.description(), v.type(), v.headerName(), v.environmentId(), names.get(v.environmentId()),
                v.allowedHosts(), v.valueVersion(), v.createdAt(), v.updatedAt(), v.rotatedAt(), v.lastUsedAt(),
                v.version())).toList();
    }

    private OffsetDateTime now() {
        return OffsetDateTime.ofInstant(clock.instant(), ZoneOffset.UTC);
    }

    private Optional<Row> find(UUID id) {
        return jdbc.sql("select " + COLUMNS + " from credential where tenant_id = :t and id = :id")
                .param("t", TenantContext.require()).param("id", id).query((rs, i) -> row(rs)).optional();
    }

    private Row require(UUID id) {
        return find(id).orElseThrow(() -> ApiException.notFound("Credential"));
    }

    // ------------------------------------------------------------------------------------------
    // Management
    // ------------------------------------------------------------------------------------------

    public StoreStatus status() {
        access.require(Permission.CREDENTIAL_READ);
        return new StoreStatus(store.configured(), "HashiCorp Vault");
    }

    @Transactional(readOnly = true)
    public List<CredentialView> list() {
        access.require(Permission.CREDENTIAL_READ);
        return named(jdbc.sql("select " + COLUMNS + " from credential where tenant_id = :t order by name, created_at")
                .param("t", TenantContext.require()).query((rs, i) -> row(rs).view()).list());
    }

    @Transactional(readOnly = true)
    public CredentialView get(UUID id) {
        access.require(Permission.CREDENTIAL_READ);
        return named(List.of(require(id).view())).getFirst();
    }

    @Transactional
    public CredentialView create(CredentialInput input) {
        access.require(Permission.CREDENTIAL_MANAGE);
        CurrentUser user = currentUser.get();
        UUID tenant = TenantContext.require();
        String name = input.name() == null ? "" : input.name().strip();
        if (!NAME.matcher(name).matches()) {
            throw ApiException.badRequest("The name must start with a letter or '_' and contain only letters, digits "
                    + "and '_' (at most 64).");
        }
        String type = input.type() == null ? "" : input.type().strip().toUpperCase(Locale.ROOT);
        if (!FIELDS.containsKey(type)) {
            throw ApiException.badRequest("The type must be one of " + FIELDS.keySet() + ".");
        }
        String header = null;
        if ("API_KEY".equals(type)) {
            header = input.headerName() == null || input.headerName().isBlank() ? "X-Api-Key" : input.headerName().strip();
            if (!HEADER.matcher(header).matches() || RESERVED_HEADERS.contains(header.toLowerCase(Locale.ROOT))) {
                throw ApiException.badRequest("'" + header + "' cannot carry an API key. Use a header such as X-Api-Key.");
            }
        }
        if (input.environmentId() != null && directory.environmentStatus(input.environmentId()).isEmpty()) {
            throw ApiException.badRequest("The environment does not exist.");
        }
        List<String> hosts = hosts(input.allowedHosts());
        String description = description(input.description());
        Map<String, String> values = values(type, input.values());
        boolean taken = jdbc.sql("""
                        select exists (select 1 from credential where tenant_id = :t and name = :n
                                          and environment_id is not distinct from :e)""")
                .param("t", tenant).param("n", name).param("e", input.environmentId()).query(Boolean.class).single();
        if (taken) {
            throw ApiException.conflict("A credential named '" + name + "' already exists"
                    + (input.environmentId() == null ? " for all environments." : " for this environment."));
        }
        UUID id = jdbc.sql("select uuidv7()").query(UUID.class).single();
        String path = "tenants/" + tenant + "/credentials/" + id;
        int secretVersion = store.write(path, values);
        OffsetDateTime now = now();
        try {
            jdbc.sql("""
                            insert into credential (id, tenant_id, name, description, type, header_name, environment_id,
                                                    allowed_hosts, secret_path, secret_version, created_by, created_at,
                                                    updated_at, rotated_at)
                            values (:id, :t, :n, :d, :ty, :h, :e, :hosts, :p, :sv, :u, :now, :now, :now)""")
                    .param("id", id).param("t", tenant).param("n", name).param("d", description).param("ty", type)
                    .param("h", header).param("e", input.environmentId()).param("hosts", hosts.toArray(String[]::new))
                    .param("p", path).param("sv", secretVersion).param("u", user.id()).param("now", now).update();
        } catch (RuntimeException e) {
            deleteQuietly(path);
            throw e;
        }
        afterRollback(() -> deleteQuietly(path));
        Map<String, Object> details = new LinkedHashMap<>();
        details.put("name", name);
        details.put("type", type);
        details.put("allowedHosts", hosts);
        if (input.environmentId() != null) {
            details.put("environmentId", input.environmentId().toString());
        }
        audit.record(user.actor(), "CREDENTIAL_CREATED", "credential", id, details);
        return get(id);
    }

    @Transactional
    public CredentialView update(UUID id, CredentialUpdate update) {
        access.require(Permission.CREDENTIAL_MANAGE);
        CurrentUser user = currentUser.get();
        CredentialView before = require(id).view();
        List<String> hosts = hosts(update.allowedHosts());
        int changed = jdbc.sql("""
                        update credential set description = :d, allowed_hosts = :hosts, updated_at = :now,
                               version = version + 1
                         where tenant_id = :t and id = :id and version = :v""")
                .param("d", description(update.description())).param("hosts", hosts.toArray(String[]::new))
                .param("now", now()).param("t", TenantContext.require()).param("id", id).param("v", update.version())
                .update();
        if (changed == 0) {
            throw ApiException.staleVersion("The credential");
        }
        audit.record(user.actor(), "CREDENTIAL_UPDATED", "credential", id, Map.of("name", before.name(),
                "allowedHosts", Map.of("before", before.allowedHosts(), "after", hosts)));
        return get(id);
    }

    /** Stores a new value. Running tasks that already read the old one are unaffected. */
    @Transactional
    public CredentialView rotate(UUID id, Map<String, String> newValues, long version) {
        access.require(Permission.CREDENTIAL_MANAGE);
        CurrentUser user = currentUser.get();
        Row row = require(id);
        if (row.view().version() != version) {
            throw ApiException.staleVersion("The credential");
        }
        Map<String, String> values = values(row.view().type(), newValues);
        int secretVersion = store.write(row.secretPath(), values);
        OffsetDateTime now = now();
        int changed = jdbc.sql("""
                        update credential set secret_version = :sv, rotated_at = :now, updated_at = :now,
                               version = version + 1
                         where tenant_id = :t and id = :id and version = :v""")
                .param("sv", secretVersion).param("now", now).param("t", TenantContext.require()).param("id", id)
                .param("v", version).update();
        if (changed == 0) {
            throw ApiException.staleVersion("The credential");
        }
        audit.record(user.actor(), "CREDENTIAL_ROTATED", "credential", id,
                Map.of("name", row.view().name(), "valueVersion", secretVersion));
        return get(id);
    }

    @Transactional
    public void delete(UUID id) {
        access.require(Permission.CREDENTIAL_MANAGE);
        CurrentUser user = currentUser.get();
        Row row = require(id);
        jdbc.sql("delete from credential where tenant_id = :t and id = :id")
                .param("t", TenantContext.require()).param("id", id).update();
        audit.record(user.actor(), "CREDENTIAL_DELETED", "credential", id, Map.of("name", row.view().name()));
        afterCommit(() -> deleteQuietly(row.secretPath()));
    }

    // ------------------------------------------------------------------------------------------
    // CredentialDirectory
    // ------------------------------------------------------------------------------------------

    @Override
    @Transactional(readOnly = true)
    public Optional<CredentialBinding> resolve(String name, UUID environmentId) {
        return jdbc.sql("select " + COLUMNS + """
                         from credential
                        where tenant_id = :t and name = :n and (environment_id is null or environment_id = :e)
                        order by environment_id nulls last limit 1""")
                .param("t", TenantContext.require()).param("n", name).param("e", environmentId)
                .query((rs, i) -> row(rs).view()).optional()
                .map(v -> new CredentialBinding(v.id(), v.name(), v.type(), v.headerName(), v.allowedHosts()));
    }

    @Override
    @Transactional
    public CredentialMaterial reveal(UUID credentialId, String actorLabel, Map<String, Object> context) {
        Row row = find(credentialId).orElseThrow(() -> ApiException.notFound("Credential"));
        CredentialView v = row.view();
        Map<String, String> values = store.read(row.secretPath(), v.valueVersion());
        jdbc.sql("update credential set last_used_at = :now where tenant_id = :t and id = :id")
                .param("now", now()).param("t", TenantContext.require()).param("id", credentialId).update();
        Map<String, Object> details = new LinkedHashMap<>(context);
        details.put("name", v.name());
        details.put("valueVersion", v.valueVersion());
        audit.record(new Actor(null, actorLabel), "CREDENTIAL_USED", "credential", credentialId, details);
        return new CredentialMaterial(v.id(), v.name(), v.type(), v.headerName(), v.allowedHosts(), values);
    }

    // ------------------------------------------------------------------------------------------
    // Validation
    // ------------------------------------------------------------------------------------------

    static List<String> hosts(List<String> input) {
        if (input == null || input.isEmpty()) {
            throw ApiException.badRequest("List at least one host the credential may be sent to.");
        }
        List<String> hosts = new ArrayList<>();
        for (String raw : input) {
            String h = raw == null ? "" : raw.strip().toLowerCase(Locale.ROOT);
            if (h.length() > 253 || !HOST.matcher(h).matches() || h.equals("*.") || h.startsWith("*.") && h.indexOf('.', 2) < 0) {
                throw ApiException.badRequest("'" + raw + "' is not a host name. Use names such as api.example.com or "
                        + "*.example.com, without scheme, port or path.");
            }
            if (!hosts.contains(h)) {
                hosts.add(h);
            }
        }
        if (hosts.size() > 20) {
            throw ApiException.badRequest("A credential may list at most 20 hosts.");
        }
        return hosts;
    }

    private static String description(String description) {
        String d = description == null ? "" : description.strip();
        if (d.length() > 2000) {
            throw ApiException.badRequest("The description may be at most 2000 characters.");
        }
        return d;
    }

    static Map<String, String> values(String type, Map<String, String> input) {
        List<String> fields = FIELDS.get(type);
        Map<String, String> values = new LinkedHashMap<>();
        for (String field : fields) {
            String value = input == null ? null : input.get(field);
            if (value == null || value.isBlank()) {
                throw ApiException.badRequest("A " + type + " credential needs a value for '" + field + "'.");
            }
            if (value.length() > MAX_VALUE_LENGTH || value.chars().anyMatch(c -> c == '\r' || c == '\n' || c == 0)) {
                throw ApiException.badRequest("'" + field + "' must be a single line of at most " + MAX_VALUE_LENGTH
                        + " characters.");
            }
            if ("username".equals(field) && value.contains(":")) {
                throw ApiException.badRequest("A Basic authentication user name cannot contain ':'.");
            }
            values.put(field, value);
        }
        if (input != null && !fields.containsAll(input.keySet())) {
            throw ApiException.badRequest("A " + type + " credential takes only " + fields + ".");
        }
        return values;
    }

    private void deleteQuietly(String path) {
        try {
            store.delete(path);
        } catch (RuntimeException e) {
            log.warn("Could not delete the unused secret at {}: {}", path, e.getMessage());
        }
    }

    private static void afterCommit(Runnable action) {
        if (TransactionSynchronizationManager.isSynchronizationActive()) {
            TransactionSynchronizationManager.registerSynchronization(new TransactionSynchronization() {
                @Override
                public void afterCommit() {
                    action.run();
                }
            });
        } else {
            action.run();
        }
    }

    private static void afterRollback(Runnable action) {
        if (TransactionSynchronizationManager.isSynchronizationActive()) {
            TransactionSynchronizationManager.registerSynchronization(new TransactionSynchronization() {
                @Override
                public void afterCompletion(int status) {
                    if (status == STATUS_ROLLED_BACK) {
                        action.run();
                    }
                }
            });
        }
    }
}
