package com.studioautomation.platform.workflow;

import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Deque;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import java.util.regex.Pattern;

import com.studioautomation.platform.workflow.ActivityCatalog.ActivitySpec;
import com.studioautomation.platform.workflow.ActivityCatalog.PortKind;
import com.studioautomation.platform.workflow.ActivityCatalog.PortSpec;
import com.studioautomation.platform.workflow.WorkflowDefinition.Connection;
import com.studioautomation.platform.workflow.WorkflowDefinition.Node;

/**
 * Structure of a workflow: which node follows which, and which scope (region) each node runs in.
 *
 * <p>The main path is the root region. A REGION port (loop body, parallel branch, try, catch)
 * starts a nested region that ends where its path ends; control then continues on the
 * container's FLOW port. Connections may not cross region boundaries and the graph must be
 * acyclic: repetition is expressed with For each / While, never with a back-connection.
 */
public final class WorkflowGraph {

    public static final Pattern NODE_ID = Pattern.compile("^[A-Za-z][A-Za-z0-9_-]{0,63}$");

    /** A scope: the main path (container null) or the body behind a container's REGION port. */
    public record Region(String id, String containerNodeId, String port, Region parent) {
        public boolean isRoot() {
            return containerNodeId == null;
        }
    }

    public static final Region ROOT = new Region("root", null, null, null);

    private final ActivityCatalog catalog;
    private final Map<String, Node> nodes = new LinkedHashMap<>();
    private final Map<String, Map<String, String>> outgoing = new HashMap<>();
    private final Map<String, Region> regionOf = new HashMap<>();
    private final Map<String, Region> regions = new HashMap<>();
    private final List<ValidationIssue> issues = new ArrayList<>();
    private String startId;
    private boolean acyclic = true;

    private WorkflowGraph(ActivityCatalog catalog) {
        this.catalog = catalog;
    }

    public static WorkflowGraph analyze(WorkflowDefinition definition, ActivityCatalog catalog) {
        WorkflowGraph graph = new WorkflowGraph(catalog);
        graph.indexNodes(definition);
        graph.indexConnections(definition);
        graph.findCycles();
        graph.assignRegions();
        graph.checkPorts();
        return graph;
    }

    public List<ValidationIssue> issues() {
        return issues;
    }

    public Optional<String> startId() {
        return Optional.ofNullable(startId);
    }

    public Map<String, Node> nodes() {
        return nodes;
    }

    /** The node connected to a node's output port, if any. */
    public Optional<String> next(String nodeId, String port) {
        return Optional.ofNullable(outgoing.getOrDefault(nodeId, Map.of()).get(port));
    }

    public Optional<Region> regionOf(String nodeId) {
        return Optional.ofNullable(regionOf.get(nodeId));
    }

    public boolean isAcyclic() {
        return acyclic;
    }

    /** Whether {@code region} is {@code ancestor} or nested inside it. */
    public static boolean within(Region region, Region ancestor) {
        for (Region r = region; r != null; r = r.parent()) {
            if (r.id().equals(ancestor.id())) {
                return true;
            }
        }
        return false;
    }

    public Region regionFor(String containerId, String port) {
        return regions.get(containerId + ":" + port);
    }

    private void indexNodes(WorkflowDefinition definition) {
        for (Node node : definition.nodes()) {
            if (!NODE_ID.matcher(node.id()).matches()) {
                issues.add(ValidationIssue.error("invalid-node-id", "Activity id '" + node.id()
                        + "' must start with a letter and contain only letters, digits, '-' or '_' (max 64).", node.id(), null));
                continue;
            }
            if (nodes.putIfAbsent(node.id(), node) != null) {
                issues.add(ValidationIssue.error("duplicate-node-id", "Two activities share the id '" + node.id() + "'.",
                        node.id(), null));
                continue;
            }
            if (catalog.find(node.type()).isEmpty()) {
                issues.add(ValidationIssue.error("unknown-activity", "Unknown activity type '" + node.type() + "'.",
                        node.id(), null));
            }
            if (ActivityCatalog.START.equals(node.type())) {
                if (startId != null) {
                    issues.add(ValidationIssue.error("multiple-starts", "A workflow has exactly one Start.", node.id(), null));
                } else {
                    startId = node.id();
                }
            }
        }
        if (startId == null) {
            issues.add(ValidationIssue.error("missing-start", "The workflow has no Start activity.", null, null));
        }
    }

    private void indexConnections(WorkflowDefinition definition) {
        for (Connection c : definition.connections()) {
            Node source = nodes.get(c.source());
            Node target = nodes.get(c.target());
            if (source == null || target == null) {
                issues.add(ValidationIssue.error("dangling-connection", "A connection refers to an activity that does not exist ("
                        + (source == null ? c.source() : c.target()) + ").", source == null ? null : source.id(), null));
                continue;
            }
            boolean portExists = catalog.ports(source).stream().anyMatch(p -> p.name().equals(c.sourcePort()));
            if (!portExists) {
                issues.add(ValidationIssue.error("unknown-port", "'" + source.displayName() + "' has no output '"
                        + c.sourcePort() + "'.", source.id(), null));
                continue;
            }
            if (ActivityCatalog.START.equals(target.type())) {
                issues.add(ValidationIssue.error("connection-to-start", "Nothing may connect into Start.", source.id(), null));
                continue;
            }
            Map<String, String> ports = outgoing.computeIfAbsent(source.id(), k -> new LinkedHashMap<>());
            if (ports.putIfAbsent(c.sourcePort(), target.id()) != null) {
                issues.add(ValidationIssue.error("port-connected-twice", "Output '" + c.sourcePort() + "' of '"
                        + source.displayName() + "' is connected more than once; each output leads to one activity.",
                        source.id(), null));
            }
        }
    }

    private void findCycles() {
        Map<String, Integer> state = new HashMap<>();
        for (String id : nodes.keySet()) {
            if (!state.containsKey(id)) {
                dfs(id, state);
            }
        }
    }

    private void dfs(String start, Map<String, Integer> state) {
        // Iterative depth-first search; 1 = on stack, 2 = done.
        Deque<Map.Entry<String, java.util.Iterator<String>>> stack = new ArrayDeque<>();
        state.put(start, 1);
        stack.push(Map.entry(start, outgoing.getOrDefault(start, Map.of()).values().iterator()));
        while (!stack.isEmpty()) {
            var top = stack.peek();
            if (top.getValue().hasNext()) {
                String next = top.getValue().next();
                Integer s = state.get(next);
                if (s == null) {
                    state.put(next, 1);
                    stack.push(Map.entry(next, outgoing.getOrDefault(next, Map.of()).values().iterator()));
                } else if (s == 1) {
                    acyclic = false;
                    issues.add(ValidationIssue.error("cycle", "The connection from '" + nodes.get(top.getKey()).displayName()
                            + "' back to '" + nodes.get(next).displayName()
                            + "' forms a loop. Use For each or While to repeat steps.", top.getKey(), null));
                }
            } else {
                state.put(top.getKey(), 2);
                stack.pop();
            }
        }
    }

    private void assignRegions() {
        if (startId == null) {
            return;
        }
        regionOf.put(startId, ROOT);
        Deque<String> queue = new ArrayDeque<>(List.of(startId));
        Set<String> reported = new HashSet<>();
        while (!queue.isEmpty()) {
            String id = queue.poll();
            Node node = nodes.get(id);
            Region region = regionOf.get(id);
            for (var entry : outgoing.getOrDefault(id, Map.of()).entrySet()) {
                PortSpec port = port(node, entry.getKey());
                Region target = port != null && port.kind() == PortKind.REGION
                        ? regions.computeIfAbsent(id + ":" + entry.getKey(),
                                k -> new Region(k, id, entry.getKey(), region))
                        : region;
                Region existing = regionOf.get(entry.getValue());
                if (existing == null) {
                    regionOf.put(entry.getValue(), target);
                    queue.add(entry.getValue());
                } else if (!existing.id().equals(target.id()) && reported.add(entry.getValue())) {
                    issues.add(ValidationIssue.error("crosses-scope", "'" + nodes.get(entry.getValue()).displayName()
                            + "' is reached from two different scopes (for example from inside and outside a loop body, "
                            + "or from two parallel branches). Connections cannot jump into or out of a body, branch or "
                            + "try/catch block.", entry.getValue(), null));
                }
            }
        }
        for (Node node : nodes.values()) {
            if (!regionOf.containsKey(node.id())) {
                issues.add(ValidationIssue.error("unreachable", "'" + node.displayName()
                        + "' is not connected to the flow from Start.", node.id(), null));
            }
        }
    }

    private void checkPorts() {
        for (Node node : nodes.values()) {
            Region region = regionOf.get(node.id());
            if (region == null) {
                continue;
            }
            for (PortSpec port : catalog.ports(node)) {
                if (next(node.id(), port.name()).isPresent()) {
                    continue;
                }
                if (port.kind() == PortKind.REGION) {
                    issues.add(ValidationIssue.warning("empty-body", "'" + port.label() + "' of '" + node.displayName()
                            + "' has no activities.", node.id(), null));
                } else if (region.isRoot()) {
                    issues.add(ValidationIssue.error("unconnected-output", "Output '" + port.label() + "' of '"
                            + node.displayName() + "' is not connected. Every path of the main flow must end with End or Throw.",
                            node.id(), null));
                }
            }
        }
    }

    private PortSpec port(Node node, String name) {
        return catalog.ports(node).stream().filter(p -> p.name().equals(name)).findFirst().orElse(null);
    }

    public Optional<ActivitySpec> spec(Node node) {
        return catalog.find(node.type());
    }
}
