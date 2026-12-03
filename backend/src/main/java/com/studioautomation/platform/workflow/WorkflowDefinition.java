package com.studioautomation.platform.workflow;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.TreeMap;
import java.util.UUID;

/**
 * Canonical, versioned workflow definition (schema {@value #SCHEMA_VERSION}). This is the single
 * source of truth for what a workflow does; the Studio edits it and the engine interprets it.
 *
 * <p>Semantics live in {@code nodes} and {@code connections}. {@code layout} only records where
 * the Studio draws each node and never affects behaviour.
 */
public record WorkflowDefinition(
        String schemaVersion,
        String description,
        List<Argument> arguments,
        List<Variable> variables,
        List<Parameter> parameters,
        List<Credential> credentials,
        Settings settings,
        Permissions permissions,
        List<Node> nodes,
        List<Connection> connections,
        Map<String, Position> layout) {

    public static final String SCHEMA_VERSION = "1.0";

    public WorkflowDefinition {
        description = description == null ? "" : description;
        arguments = arguments == null ? List.of() : List.copyOf(arguments);
        variables = variables == null ? List.of() : List.copyOf(variables);
        parameters = parameters == null ? List.of() : List.copyOf(parameters);
        credentials = credentials == null ? List.of() : List.copyOf(credentials);
        settings = settings == null ? new Settings(null) : settings;
        permissions = permissions == null ? new Permissions(List.of()) : permissions;
        nodes = nodes == null ? List.of() : List.copyOf(nodes);
        connections = connections == null ? List.of() : List.copyOf(connections);
        layout = layout == null ? Map.of() : new TreeMap<>(layout);
    }

    /** A new workflow: Start connected to End. */
    public static WorkflowDefinition starter() {
        return new WorkflowDefinition(SCHEMA_VERSION, "", List.of(), List.of(), List.of(), List.of(), null, null,
                List.of(new Node("start", "start", "Start", Map.of(), null),
                        new Node("end", "end", "End", Map.of("outputs", Map.of()), null)),
                List.of(new Connection("start", "next", "end")),
                Map.of("start", new Position(80, 200), "end", new Position(400, 200)));
    }

    public enum Direction { IN, OUT }

    /**
     * A workflow argument. IN arguments are supplied by the caller and are read-only inside the
     * workflow. OUT arguments are returned and are set by the End activity's output mappings.
     * {@code defaultValue} is a JSON literal; {@code constraint} is an optional boolean CEL
     * expression over {@code value} that inputs must satisfy.
     */
    public record Argument(String name, Direction direction, DataType type, boolean required, Object defaultValue,
                           String constraint, String description) {
        public Argument {
            direction = direction == null ? Direction.IN : direction;
            type = type == null ? DataType.ANY : type;
            constraint = constraint == null ? "" : constraint;
            description = description == null ? "" : description;
            defaultValue = Values.normalize(defaultValue);
        }
    }

    /** A workflow variable; {@code initialValue} is an optional CEL expression. */
    public record Variable(String name, DataType type, String initialValue, String description) {
        public Variable {
            type = type == null ? DataType.ANY : type;
            initialValue = initialValue == null ? "" : initialValue;
            description = description == null ? "" : description;
        }
    }

    /**
     * A reusable parameter bound to a tenant configuration key; its value is resolved for the
     * target environment at run time and is read in expressions as {@code params.<name>}.
     */
    public record Parameter(String name, DataType type, String configKey, String description) {
        public Parameter {
            type = type == null ? DataType.ANY : type;
            description = description == null ? "" : description;
        }
    }

    /**
     * A named reference to a credential held in a secret store. The definition never contains
     * secret values. Resolution requires a configured secret store (not available yet).
     */
    public record Credential(String name, String description) {
        public Credential {
            description = description == null ? "" : description;
        }
    }

    /** Workflow-wide settings. {@code timeoutSeconds} limits a whole execution (enforced by the engine). */
    public record Settings(Integer timeoutSeconds) {
    }

    /** Roles allowed to start executions of this workflow (empty: anyone allowed to run the automation). */
    public record Permissions(List<UUID> runnerRoleIds) {
        public Permissions {
            runnerRoleIds = runnerRoleIds == null ? List.of() : List.copyOf(runnerRoleIds);
        }
    }

    /** An activity instance. {@code config} holds the activity's settings as described by the catalog. */
    public record Node(String id, String type, String label, Map<String, Object> config, ErrorPolicy errorPolicy) {
        public Node {
            label = label == null ? "" : label;
            config = config == null ? Map.of() : sortedCopy(config);
        }

        /** The label, or the type when no label is set; for messages. */
        public String displayName() {
            return label.isBlank() ? type : label;
        }
    }

    /** Timeout and retry for one activity (only for activities whose catalog entry supports them). */
    public record ErrorPolicy(Integer timeoutSeconds, RetryPolicy retry) {
    }

    /** Retry with exponential backoff: waits initialIntervalSeconds × backoffCoefficient^(attempt-1). */
    public record RetryPolicy(int maxAttempts, int initialIntervalSeconds, double backoffCoefficient) {
    }

    /** Control flow from an output port of one node to another node. */
    public record Connection(String source, String sourcePort, String target) {
    }

    public record Position(double x, double y) {
    }

    public Optional<Node> node(String id) {
        return nodes.stream().filter(n -> n.id().equals(id)).findFirst();
    }

    public List<Argument> inputArguments() {
        return arguments.stream().filter(a -> a.direction() == Direction.IN).toList();
    }

    public List<Argument> outputArguments() {
        return arguments.stream().filter(a -> a.direction() == Direction.OUT).toList();
    }

    @SuppressWarnings("unchecked")
    private static Map<String, Object> sortedCopy(Map<String, Object> config) {
        Map<String, Object> sorted = new TreeMap<>();
        config.forEach((k, v) -> sorted.put(k, normalizeConfigValue(v)));
        return sorted;
    }

    private static Object normalizeConfigValue(Object value) {
        if (value instanceof Map<?, ?> map) {
            Map<String, Object> out = new LinkedHashMap<>();
            map.forEach((k, v) -> out.put(String.valueOf(k), normalizeConfigValue(v)));
            return out;
        }
        if (value instanceof List<?> list) {
            List<Object> out = new ArrayList<>();
            list.forEach(v -> out.add(normalizeConfigValue(v)));
            return out;
        }
        return Values.normalize(value);
    }
}
