package com.studioautomation.platform.workflow;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import tools.jackson.databind.json.JsonMapper;

/** Test helper: builds workflow definitions as JSON and reads them through the real codec. */
public final class Wf {

    private static final JsonMapper JSON = JsonMapper.builder().build();

    final List<Map<String, Object>> arguments = new ArrayList<>();
    final List<Map<String, Object>> variables = new ArrayList<>();
    final List<Map<String, Object>> parameters = new ArrayList<>();
    final List<Map<String, Object>> nodes = new ArrayList<>();
    final List<Map<String, Object>> connections = new ArrayList<>();

    public static Wf create() {
        return new Wf();
    }

    public Wf in(String name, String type, boolean required) {
        arguments.add(map("name", name, "direction", "IN", "type", type, "required", required));
        return this;
    }

    public Wf in(String name, String type, boolean required, String constraint) {
        arguments.add(map("name", name, "direction", "IN", "type", type, "required", required, "constraint", constraint));
        return this;
    }

    public Wf out(String name, String type) {
        arguments.add(map("name", name, "direction", "OUT", "type", type, "required", true));
        return this;
    }

    public Wf var(String name, String type, String initialValue) {
        variables.add(map("name", name, "type", type, "initialValue", initialValue));
        return this;
    }

    public Wf param(String name, String type, String configKey) {
        parameters.add(map("name", name, "type", type, "configKey", configKey));
        return this;
    }

    public Wf node(String id, String type, Object... config) {
        nodes.add(map("id", id, "type", type, "label", id, "config", map(config)));
        return this;
    }

    public Wf nodeWithPolicy(String id, String type, Map<String, Object> errorPolicy, Object... config) {
        nodes.add(map("id", id, "type", type, "label", id, "config", map(config), "errorPolicy", errorPolicy));
        return this;
    }

    public Wf link(String source, String port, String target) {
        connections.add(map("source", source, "sourcePort", port, "target", target));
        return this;
    }

    /** The definition as plain JSON-compatible maps, for sending over HTTP. */
    public Map<String, Object> asMap() {
        return map("schemaVersion", "1.0", "arguments", arguments, "variables", variables,
                "parameters", parameters, "nodes", nodes, "connections", connections);
    }

    public String json() {
        return JSON.writeValueAsString(asMap());
    }

    public WorkflowDefinition build() {
        return new WorkflowCodec().read(json());
    }

    public static Map<String, Object> map(Object... kv) {
        Map<String, Object> m = new LinkedHashMap<>();
        for (int i = 0; i < kv.length; i += 2) {
            m.put((String) kv[i], kv[i + 1]);
        }
        return m;
    }

    public static List<Object> list(Object... items) {
        return List.of(items);
    }
}
