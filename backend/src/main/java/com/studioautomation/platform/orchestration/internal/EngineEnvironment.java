package com.studioautomation.platform.orchestration.internal;

import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.Optional;
import java.util.UUID;

import com.studioautomation.platform.configuration.ConfigurationLookup;
import com.studioautomation.platform.controlcenter.AutomationDirectory;
import com.studioautomation.platform.identity.RoleDirectory;
import com.studioautomation.platform.workflow.Values;
import com.studioautomation.platform.workflow.WorkflowCodec;
import com.studioautomation.platform.workflow.WorkflowEnvironment;

/**
 * Tenant data for an execution, memoized in the execution's snapshot (ADR-0006). The first lookup
 * of a configuration value, role or sub-workflow version is stored; every later replay sees the
 * same answer even if the tenant's data changes while the execution runs.
 *
 * <p>Snapshot entries are {@code {"v": value}} when present and {@code {}} when absent.
 */
final class EngineEnvironment implements WorkflowEnvironment {

    private final Map<String, Object> snapshot;
    private final AutomationDirectory directory;
    private final ConfigurationLookup configuration;
    private final RoleDirectory roles;
    private final WorkflowCodec codec;
    private final Map<UUID, Optional<SubWorkflow>> parsed = new HashMap<>();
    private boolean changed;

    EngineEnvironment(Map<String, Object> snapshot, AutomationDirectory directory, ConfigurationLookup configuration,
                      RoleDirectory roles, WorkflowCodec codec) {
        this.snapshot = new LinkedHashMap<>(snapshot == null ? Map.of() : snapshot);
        this.directory = directory;
        this.configuration = configuration;
        this.roles = roles;
        this.codec = codec;
    }

    Map<String, Object> snapshot() {
        return snapshot;
    }

    boolean changed() {
        return changed;
    }

    @Override
    public Optional<SubWorkflow> subWorkflow(UUID automationId, int versionNumber) {
        Optional<Object> versionId = memo("sub:" + automationId + "@" + versionNumber,
                () -> directory.version(automationId, versionNumber).filter(v -> "PUBLISHED".equals(v.status()))
                        .map(v -> v.id().toString()));
        return versionId.flatMap(id -> parsed.computeIfAbsent(UUID.fromString((String) id),
                vid -> directory.versionById(vid).map(v -> new SubWorkflow(automationId, v.automationName(),
                        versionNumber, codec.read(v.definition())))));
    }

    @Override
    public boolean configurationKeyExists(String key) {
        return memo("configKey:" + key, () -> Optional.of(configuration.exists(key))).map(Boolean.TRUE::equals)
                .orElse(false);
    }

    @Override
    public Optional<Object> configurationValue(String key, UUID environmentId) {
        return memo("config:" + key + "@" + environmentId,
                () -> configuration.value(key, environmentId).map(Values::fromJson));
    }

    @Override
    public boolean roleExists(UUID roleId) {
        return memo("role:" + roleId, () -> Optional.of(roles.roleExists(roleId))).map(Boolean.TRUE::equals)
                .orElse(false);
    }

    private Optional<Object> memo(String key, java.util.function.Supplier<Optional<?>> lookup) {
        Object entry = snapshot.get(key);
        if (entry instanceof Map<?, ?> stored) {
            return stored.containsKey("v") ? Optional.ofNullable(stored.get("v")) : Optional.empty();
        }
        Optional<?> value = lookup.get();
        Map<String, Object> stored = new LinkedHashMap<>();
        value.ifPresent(v -> stored.put("v", v));
        snapshot.put(key, stored);
        changed = true;
        return value.map(v -> v);
    }
}
