package com.studioautomation.platform.workflow;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.TreeSet;
import java.util.function.Function;

import com.studioautomation.platform.workflow.WorkflowDefinition.Connection;
import com.studioautomation.platform.workflow.WorkflowDefinition.Node;

/** Structural comparison of two workflow definitions, for version comparison in the Studio. */
public final class DefinitionDiff {

    public enum Kind { ADDED, REMOVED, CHANGED }

    public record FieldChange(String field, String from, String to) {
    }

    /**
     * @param area NODE, CONNECTION, ARGUMENT, VARIABLE, PARAMETER, CREDENTIAL, DESCRIPTION, SETTINGS or PERMISSIONS
     * @param key  the node id, connection ("source:port → target") or declaration name
     */
    public record Change(Kind kind, String area, String key, String label, List<FieldChange> fields) {
    }

    /** @param layoutChanged whether node positions differ (positions never affect behaviour) */
    public record Result(List<Change> changes, boolean layoutChanged, String fromHash, String toHash) {
        public boolean identical() {
            return changes.isEmpty() && !layoutChanged;
        }
    }

    private final WorkflowCodec codec;

    public DefinitionDiff(WorkflowCodec codec) {
        this.codec = codec;
    }

    public Result compare(WorkflowDefinition from, WorkflowDefinition to) {
        List<Change> changes = new ArrayList<>();
        if (!from.description().equals(to.description())) {
            changes.add(new Change(Kind.CHANGED, "DESCRIPTION", "description", "Description",
                    List.of(new FieldChange("description", abbreviate(from.description()), abbreviate(to.description())))));
        }
        compareById(changes, "ARGUMENT", from.arguments(), to.arguments(), WorkflowDefinition.Argument::name,
                a -> a.name() + " (" + a.direction() + ")");
        compareById(changes, "VARIABLE", from.variables(), to.variables(), WorkflowDefinition.Variable::name,
                WorkflowDefinition.Variable::name);
        compareById(changes, "PARAMETER", from.parameters(), to.parameters(), WorkflowDefinition.Parameter::name,
                WorkflowDefinition.Parameter::name);
        compareById(changes, "CREDENTIAL", from.credentials(), to.credentials(), WorkflowDefinition.Credential::name,
                WorkflowDefinition.Credential::name);
        if (!Objects.equals(from.settings(), to.settings())) {
            changes.add(new Change(Kind.CHANGED, "SETTINGS", "settings", "Settings", fields(from.settings(), to.settings())));
        }
        if (!Objects.equals(from.permissions(), to.permissions())) {
            changes.add(new Change(Kind.CHANGED, "PERMISSIONS", "permissions", "Permissions",
                    fields(from.permissions(), to.permissions())));
        }
        compareById(changes, "NODE", from.nodes(), to.nodes(), Node::id, n -> n.displayName() + " (" + n.type() + ")");
        compareById(changes, "CONNECTION", from.connections(), to.connections(),
                c -> c.source() + ":" + c.sourcePort() + " → " + c.target(), c -> connectionLabel(c, from, to));
        boolean layoutChanged = !from.layout().equals(to.layout());
        return new Result(changes, layoutChanged, codec.hash(from), codec.hash(to));
    }

    private <T> void compareById(List<Change> changes, String area, List<T> from, List<T> to, Function<T, String> id,
                                 Function<T, String> label) {
        Map<String, T> a = index(from, id);
        Map<String, T> b = index(to, id);
        for (String key : new TreeSet<>(a.keySet())) {
            if (!b.containsKey(key)) {
                changes.add(new Change(Kind.REMOVED, area, key, label.apply(a.get(key)), List.of()));
            } else if (!Objects.equals(a.get(key), b.get(key))) {
                changes.add(new Change(Kind.CHANGED, area, key, label.apply(b.get(key)), fields(a.get(key), b.get(key))));
            }
        }
        for (String key : new TreeSet<>(b.keySet())) {
            if (!a.containsKey(key)) {
                changes.add(new Change(Kind.ADDED, area, key, label.apply(b.get(key)), List.of()));
            }
        }
    }

    /** Field-level differences of two records (one level; nested values compared as JSON text). */
    private List<FieldChange> fields(Object from, Object to) {
        Map<String, Object> a = flatten(from);
        Map<String, Object> b = flatten(to);
        List<FieldChange> out = new ArrayList<>();
        TreeSet<String> keys = new TreeSet<>(a.keySet());
        keys.addAll(b.keySet());
        for (String key : keys) {
            String x = render(a.get(key));
            String y = render(b.get(key));
            if (!Objects.equals(x, y)) {
                out.add(new FieldChange(key, x, y));
            }
        }
        return out;
    }

    private Map<String, Object> flatten(Object record) {
        Map<String, Object> out = new LinkedHashMap<>();
        if (record == null) {
            return out;
        }
        if (record instanceof Node n) {
            out.put("label", n.label());
            out.put("type", n.type());
            n.config().forEach((k, v) -> out.put("config." + k, v));
            out.put("errorPolicy", n.errorPolicy());
            return out;
        }
        for (var component : record.getClass().getRecordComponents()) {
            try {
                out.put(component.getName(), component.getAccessor().invoke(record));
            } catch (ReflectiveOperationException e) {
                throw new IllegalStateException(e);
            }
        }
        return out;
    }

    private String render(Object value) {
        if (value == null) {
            return null;
        }
        if (value instanceof String s) {
            return abbreviate(s);
        }
        return abbreviate(String.valueOf(value));
    }

    private static String connectionLabel(Connection c, WorkflowDefinition from, WorkflowDefinition to) {
        String source = to.node(c.source()).or(() -> from.node(c.source())).map(Node::displayName).orElse(c.source());
        String target = to.node(c.target()).or(() -> from.node(c.target())).map(Node::displayName).orElse(c.target());
        return source + " [" + c.sourcePort() + "] → " + target;
    }

    private static <T> Map<String, T> index(List<T> items, Function<T, String> id) {
        Map<String, T> map = new LinkedHashMap<>();
        items.forEach(item -> map.putIfAbsent(id.apply(item), item));
        return map;
    }

    private static String abbreviate(String s) {
        return s.length() <= 300 ? s : s.substring(0, 297) + "...";
    }
}
