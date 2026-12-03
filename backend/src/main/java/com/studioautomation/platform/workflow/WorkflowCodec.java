package com.studioautomation.platform.workflow;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.Comparator;
import java.util.HexFormat;
import java.util.List;

import com.fasterxml.jackson.annotation.JsonInclude;
import tools.jackson.core.JacksonException;
import tools.jackson.databind.DeserializationFeature;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.MapperFeature;
import tools.jackson.databind.SerializationFeature;
import tools.jackson.databind.json.JsonMapper;

import com.studioautomation.platform.workflow.WorkflowDefinition.Connection;
import com.studioautomation.platform.workflow.WorkflowDefinition.Node;

/**
 * Reads and writes workflow definitions. The canonical form sorts nodes, connections and every
 * object key, so the same workflow always produces the same text and hash. That keeps exports
 * diffable in Git and lets published versions be checked for integrity.
 */
public final class WorkflowCodec {

    /** Upper bound for a definition's canonical JSON. */
    public static final int MAX_BYTES = 1_000_000;
    public static final int MAX_NODES = 500;

    private static final JsonMapper READER = JsonMapper.builder()
            .enable(DeserializationFeature.FAIL_ON_UNKNOWN_PROPERTIES)
            .enable(DeserializationFeature.FAIL_ON_NULL_FOR_PRIMITIVES)
            .enable(DeserializationFeature.FAIL_ON_TRAILING_TOKENS)
            .build();

    private static final JsonMapper CANONICAL = JsonMapper.builder()
            .enable(MapperFeature.SORT_PROPERTIES_ALPHABETICALLY)
            .enable(SerializationFeature.ORDER_MAP_ENTRIES_BY_KEYS)
            .changeDefaultPropertyInclusion(incl -> incl.withValueInclusion(JsonInclude.Include.NON_NULL))
            .build();

    /** A definition that could not be read at all (not JSON, wrong shape or too large). */
    public static final class InvalidDefinitionException extends RuntimeException {
        public InvalidDefinitionException(String message) {
            super(message);
        }
    }

    public WorkflowDefinition read(String json) {
        if (json == null || json.isBlank()) {
            throw new InvalidDefinitionException("The workflow definition is empty.");
        }
        if (json.getBytes(StandardCharsets.UTF_8).length > MAX_BYTES) {
            throw new InvalidDefinitionException("The workflow definition is larger than 1 MB.");
        }
        try {
            return check(READER.readValue(json, WorkflowDefinition.class));
        } catch (JacksonException e) {
            throw new InvalidDefinitionException("The workflow definition is not valid: " + e.getOriginalMessage()
                    + location(e));
        }
    }

    public WorkflowDefinition read(JsonNode json) {
        if (json == null || !json.isObject()) {
            throw new InvalidDefinitionException("The workflow definition must be a JSON object.");
        }
        return read(json.toString());
    }

    /** Canonical compact JSON. */
    public String canonical(WorkflowDefinition definition) {
        return CANONICAL.writeValueAsString(sorted(definition));
    }

    /** Canonical JSON, indented for people (exports). Same content as {@link #canonical}. */
    public String pretty(WorkflowDefinition definition) {
        return CANONICAL.writerWithDefaultPrettyPrinter().writeValueAsString(sorted(definition)) + "\n";
    }

    public JsonNode toTree(WorkflowDefinition definition) {
        return CANONICAL.readTree(canonical(definition));
    }

    /** SHA-256 of the canonical JSON, hex encoded. */
    public String hash(WorkflowDefinition definition) {
        try {
            byte[] digest = MessageDigest.getInstance("SHA-256")
                    .digest(canonical(definition).getBytes(StandardCharsets.UTF_8));
            return HexFormat.of().formatHex(digest);
        } catch (NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }

    private static WorkflowDefinition check(WorkflowDefinition d) {
        if (d == null) {
            throw new InvalidDefinitionException("The workflow definition is empty.");
        }
        if (!WorkflowDefinition.SCHEMA_VERSION.equals(d.schemaVersion())) {
            throw new InvalidDefinitionException("Unsupported schemaVersion '" + d.schemaVersion() + "'; this platform reads "
                    + WorkflowDefinition.SCHEMA_VERSION + ".");
        }
        if (d.nodes().size() > MAX_NODES) {
            throw new InvalidDefinitionException("A workflow may have at most " + MAX_NODES + " activities.");
        }
        for (Node n : d.nodes()) {
            if (n == null || n.id() == null || n.type() == null) {
                throw new InvalidDefinitionException("Every activity needs an id and a type.");
            }
        }
        for (Connection c : d.connections()) {
            if (c == null || c.source() == null || c.sourcePort() == null || c.target() == null) {
                throw new InvalidDefinitionException("Every connection needs source, sourcePort and target.");
            }
        }
        return d;
    }

    private static WorkflowDefinition sorted(WorkflowDefinition d) {
        List<Node> nodes = d.nodes().stream().sorted(Comparator.comparing(Node::id)).toList();
        List<Connection> connections = d.connections().stream()
                .sorted(Comparator.comparing(Connection::source).thenComparing(Connection::sourcePort)
                        .thenComparing(Connection::target))
                .toList();
        return new WorkflowDefinition(d.schemaVersion(), d.description(), d.arguments(), d.variables(), d.parameters(),
                d.credentials(), d.settings(), d.permissions(), nodes, connections, d.layout());
    }

    private static String location(JacksonException e) {
        String path = e.getPath().stream()
                .map(ref -> ref.getPropertyName() != null ? "." + ref.getPropertyName() : "[" + ref.getIndex() + "]")
                .reduce("", String::concat);
        return path.isEmpty() ? "" : " (at " + path.replaceFirst("^\\.", "") + ")";
    }
}
