package com.studioautomation.platform.configuration;

import java.util.Optional;
import java.util.UUID;

import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Component;
import org.springframework.transaction.annotation.Transactional;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.json.JsonMapper;

import com.studioautomation.platform.shared.tenant.TenantContext;

/** Read access to the current tenant's configuration entries for other modules. */
@Component
public class ConfigurationLookup {

    private final JdbcClient jdbc;
    private final JsonMapper json;

    ConfigurationLookup(JdbcClient jdbc, JsonMapper json) {
        this.jdbc = jdbc;
        this.json = json;
    }

    @Transactional(readOnly = true)
    public boolean exists(String key) {
        return jdbc.sql("select exists (select 1 from configuration_entry where tenant_id = :t and key = :k)")
                .param("t", TenantContext.require()).param("k", key).query(Boolean.class).single();
    }

    /** The value for the environment if one is set there, otherwise the tenant default. */
    @Transactional(readOnly = true)
    public Optional<JsonNode> value(String key, UUID environmentId) {
        var query = environmentId == null
                ? jdbc.sql("""
                        select value::text from configuration_entry
                         where tenant_id = :t and key = :k and environment_id is null""")
                : jdbc.sql("""
                        select value::text from configuration_entry
                         where tenant_id = :t and key = :k and (environment_id = :e or environment_id is null)
                         order by environment_id nulls last limit 1""").param("e", environmentId);
        return query.param("t", TenantContext.require()).param("k", key).query(String.class).optional()
                .map(json::readTree);
    }
}
