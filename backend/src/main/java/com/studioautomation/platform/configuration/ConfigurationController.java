package com.studioautomation.platform.configuration;

import java.time.OffsetDateTime;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.regex.Pattern;

import jakarta.validation.Valid;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Size;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.json.JsonMapper;

import com.studioautomation.platform.identity.AccessControl;
import com.studioautomation.platform.identity.CurrentUserProvider;
import com.studioautomation.platform.identity.Permission;
import com.studioautomation.platform.shared.audit.AuditPublisher;
import com.studioautomation.platform.shared.tenant.TenantContext;
import com.studioautomation.platform.shared.web.ApiException;

/**
 * Configuration entries: a key with a JSON value, either the tenant default (no environment) or an
 * environment-specific override. Keys that look like secrets are rejected.
 */
@RestController
@RequestMapping("/api/v1/tenants/{tenantId}/configuration")
class ConfigurationController {

    static final int MAX_VALUE_BYTES = 16 * 1024;
    static final Pattern KEY = Pattern.compile("^[a-z][a-z0-9_.-]{0,127}$");
    static final Pattern SECRET_LIKE = Pattern.compile(
            "(password|passwd|secret|token|api[_.-]?key|credential|private[_.-]?key|connection[_.-]?string)");

    private final JdbcClient jdbc;
    private final AccessControl access;
    private final CurrentUserProvider currentUser;
    private final AuditPublisher audit;
    private final JsonMapper json;

    ConfigurationController(JdbcClient jdbc, AccessControl access, CurrentUserProvider currentUser, AuditPublisher audit,
                            JsonMapper json) {
        this.jdbc = jdbc;
        this.access = access;
        this.currentUser = currentUser;
        this.audit = audit;
        this.json = json;
    }

    record ConfigurationEntry(UUID id, String key, UUID environmentId, JsonNode value, String description,
                              OffsetDateTime updatedAt, String updatedByEmail, long version) {
    }

    /** Creates an entry when {@code version} is absent, otherwise updates that exact version. */
    record PutRequest(@NotBlank @Size(max = 128) String key, UUID environmentId, @NotNull JsonNode value,
                      @Size(max = 1000) String description, Long version) {
    }

    private static final String SELECT = """
            select c.id, c.key, c.environment_id, c.value::text as value, c.description, c.updated_at,
                   u.email as updated_by_email, c.version
              from configuration_entry c join app_user u on u.id = c.updated_by
             where c.tenant_id = :t""";

    @GetMapping
    @Transactional(readOnly = true)
    List<ConfigurationEntry> list(@PathVariable UUID tenantId) {
        access.require(Permission.CONFIG_READ);
        return jdbc.sql(SELECT + " order by c.key, c.environment_id nulls first")
                .param("t", TenantContext.require()).query(this::map).list();
    }

    @PutMapping
    @Transactional
    ConfigurationEntry put(@PathVariable UUID tenantId, @Valid @RequestBody PutRequest request) {
        access.require(Permission.CONFIG_MANAGE);
        String key = request.key().trim();
        if (!KEY.matcher(key).matches()) {
            throw ApiException.badRequest("Keys must start with a letter and contain only lowercase letters, digits, '.', '_' or '-'.");
        }
        if (SECRET_LIKE.matcher(key).find()) {
            throw ApiException.badRequest("Configuration must not hold secrets. Store credentials in the secret store "
                    + "and reference them instead.");
        }
        String value = json.writeValueAsString(request.value());
        if (value.getBytes(java.nio.charset.StandardCharsets.UTF_8).length > MAX_VALUE_BYTES) {
            throw ApiException.badRequest("Configuration values may be at most 16 KB.");
        }
        String description = request.description() == null ? "" : request.description().trim();
        UUID actorId = currentUser.get().id();
        UUID id;
        if (request.version() == null) {
            try {
                id = jdbc.sql("""
                                insert into configuration_entry (tenant_id, environment_id, key, value, description, updated_by)
                                values (:t, :env, :key, cast(:value as jsonb), :d, :by) returning id""")
                        .param("t", TenantContext.require()).param("env", request.environmentId()).param("key", key)
                        .param("value", value).param("d", description).param("by", actorId)
                        .query(UUID.class).single();
            } catch (DuplicateKeyException e) {
                throw ApiException.conflict("This key is already defined for the selected scope. Edit the existing entry.");
            }
            audit.record(currentUser.get().actor(), "CONFIGURATION_CREATED", "configuration", id, scopeDetails(key, request.environmentId()));
        } else {
            id = jdbc.sql("""
                            update configuration_entry set value = cast(:value as jsonb), description = :d, updated_by = :by,
                                   updated_at = now(), version = version + 1
                             where tenant_id = :t and key = :key and environment_id is not distinct from cast(:env as uuid)
                               and version = :v
                            returning id""")
                    .param("t", TenantContext.require()).param("env", request.environmentId()).param("key", key)
                    .param("value", value).param("d", description).param("by", actorId).param("v", request.version())
                    .query(UUID.class).optional()
                    .orElseThrow(() -> ApiException.staleVersion("Configuration entry"));
            audit.record(currentUser.get().actor(), "CONFIGURATION_UPDATED", "configuration", id, scopeDetails(key, request.environmentId()));
        }
        return jdbc.sql(SELECT + " and c.id = :id").param("t", TenantContext.require()).param("id", id).query(this::map).single();
    }

    @DeleteMapping("/{entryId}")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    @Transactional
    void delete(@PathVariable UUID tenantId, @PathVariable UUID entryId) {
        access.require(Permission.CONFIG_MANAGE);
        ConfigurationEntry entry = jdbc.sql(SELECT + " and c.id = :id").param("t", TenantContext.require()).param("id", entryId)
                .query(this::map).optional().orElseThrow(() -> ApiException.notFound("Configuration entry"));
        jdbc.sql("delete from configuration_entry where id = :id").param("id", entryId).update();
        audit.record(currentUser.get().actor(), "CONFIGURATION_DELETED", "configuration", entryId,
                scopeDetails(entry.key(), entry.environmentId()));
    }

    private static Map<String, Object> scopeDetails(String key, UUID environmentId) {
        return environmentId == null ? Map.of("key", key) : Map.of("key", key, "environmentId", environmentId.toString());
    }

    private ConfigurationEntry map(java.sql.ResultSet rs, int n) throws java.sql.SQLException {
        return new ConfigurationEntry(rs.getObject("id", UUID.class), rs.getString("key"),
                rs.getObject("environment_id", UUID.class), json.readTree(rs.getString("value")),
                rs.getString("description"), rs.getObject("updated_at", OffsetDateTime.class),
                rs.getString("updated_by_email"), rs.getLong("version"));
    }
}
