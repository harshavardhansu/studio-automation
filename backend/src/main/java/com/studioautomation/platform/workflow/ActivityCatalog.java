package com.studioautomation.platform.workflow;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;

import com.studioautomation.platform.workflow.WorkflowDefinition.Node;

/**
 * The activities a workflow may use, their output ports and configuration fields. The Studio
 * builds its palette and property forms from this catalog, so the backend stays the single
 * source of truth.
 *
 * <p>Only activities whose behaviour is fully defined are listed. Activities whose runtime
 * belongs to a later phase are marked {@link Runtime#DESIGN_ONLY}: they can be designed,
 * validated and published, but debug runs stop with an explanation when they reach them, and
 * executions refuse definitions that contain them.
 */
public final class ActivityCatalog {

    /** FLOW ports continue in the same scope; REGION ports start a nested body (loop, branch, try/catch). */
    public enum PortKind { FLOW, REGION }

    public enum Runtime { EXECUTABLE, DESIGN_ONLY }

    public enum FieldKind {
        /** CEL expression; {@code expectedType} names the required result type, if any. */
        EXPRESSION,
        TEXT,
        MULTILINE_TEXT,
        /** A new name (loop item, error variable). */
        IDENTIFIER,
        /** Name of a declared workflow variable. */
        VARIABLE_REF,
        INTEGER,
        SELECT,
        DATA_TYPE,
        /** List of {variable, value expression}. */
        ASSIGNMENTS,
        /** Map of OUT argument name to expression (End). */
        OUTPUT_MAPPINGS,
        /** Switch cases: list of {port, match expression}. */
        CASES,
        /** HTTP headers: list of {name, value expression}. */
        HEADERS,
        /** Another automation, referenced by id. */
        AUTOMATION_REF,
        /** Map of the called workflow's IN argument name to expression. */
        INPUT_MAPPINGS,
        /** Map of variable name to the called workflow's OUT argument name. */
        RESULT_MAPPINGS,
        ROLE_REF,
        CREDENTIAL_REF,
        /** Browser steps: list of {action, selector, value expression, name} (ADR-0007). */
        BROWSER_STEPS
    }

    public record PortSpec(String name, String label, PortKind kind) {
    }

    public record FieldSpec(String name, String label, FieldKind kind, boolean required, String expectedType,
                            List<String> options, Object defaultValue, String help) {
    }

    public record ActivitySpec(String type, String label, String category, String description, List<PortSpec> ports,
                               String dynamicPorts, List<FieldSpec> fields, Runtime runtime, String runtimeNote,
                               boolean supportsRetry, boolean supportsTimeout) {

        public Optional<FieldSpec> field(String name) {
            return fields.stream().filter(f -> f.name().equals(name)).findFirst();
        }
    }

    public static final String START = "start";
    public static final String END = "end";
    public static final String ASSIGN = "assign";
    public static final String LOG = "log";
    public static final String IF = "if";
    public static final String SWITCH = "switch";
    public static final String FOR_EACH = "forEach";
    public static final String WHILE = "while";
    public static final String PARALLEL = "parallel";
    public static final String TRY_CATCH = "tryCatch";
    public static final String THROW = "throw";
    public static final String DELAY = "delay";
    public static final String INVOKE_WORKFLOW = "invokeWorkflow";
    public static final String HTTP_REQUEST = "httpRequest";
    public static final String HUMAN_APPROVAL = "humanApproval";
    public static final String BROWSER_ACTIONS = "browserActions";

    /** Browser step actions and whether each needs a selector and a value. */
    public static final Map<String, List<Boolean>> BROWSER_STEP_ACTIONS = browserStepActions();
    public static final int MAX_BROWSER_STEPS = 100;

    public static final int MAX_PARALLEL_BRANCHES = 10;
    public static final int MAX_SWITCH_CASES = 50;

    private static final PortSpec NEXT = new PortSpec("next", "Next", PortKind.FLOW);

    private final Map<String, ActivitySpec> specs = new LinkedHashMap<>();

    public ActivityCatalog() {
        add(new ActivitySpec(START, "Start", "Flow", "Entry point. Every workflow has exactly one.",
                List.of(NEXT), null, List.of(), Runtime.EXECUTABLE, null, false, false));
        add(new ActivitySpec(END, "End", "Flow",
                "Finishes the workflow and sets its OUT arguments.",
                List.of(), null,
                List.of(field("outputs", "Outputs", FieldKind.OUTPUT_MAPPINGS, false, null,
                        "An expression for each OUT argument of the workflow.")),
                Runtime.EXECUTABLE, null, false, false));
        add(new ActivitySpec(ASSIGN, "Assign", "Data", "Sets one or more variables from expressions, in order.",
                List.of(NEXT), null,
                List.of(field("assignments", "Assignments", FieldKind.ASSIGNMENTS, true, null,
                        "Each entry stores the value of an expression in a workflow variable.")),
                Runtime.EXECUTABLE, null, false, false));
        add(new ActivitySpec(LOG, "Log", "Data", "Writes a message to the execution log.",
                List.of(NEXT), null,
                List.of(select("level", "Level", List.of("INFO", "WARN", "ERROR"), "INFO"),
                        field("message", "Message", FieldKind.EXPRESSION, true, "STRING",
                                "A string expression, for example 'Total: ' + string(total).")),
                Runtime.EXECUTABLE, null, false, false));
        add(new ActivitySpec(IF, "If / else", "Control", "Continues on True or False depending on a condition.",
                List.of(new PortSpec("true", "True", PortKind.FLOW), new PortSpec("false", "False", PortKind.FLOW)), null,
                List.of(field("condition", "Condition", FieldKind.EXPRESSION, true, "BOOLEAN", null)),
                Runtime.EXECUTABLE, null, false, false));
        add(new ActivitySpec(SWITCH, "Switch", "Control",
                "Compares a value with each case in order and continues on the first match, otherwise on Default.",
                List.of(new PortSpec("default", "Default", PortKind.FLOW)), "cases",
                List.of(field("value", "Value", FieldKind.EXPRESSION, true, null, null),
                        field("cases", "Cases", FieldKind.CASES, true, null,
                                "Each case has its own output. Its match expression is compared with the value using ==.")),
                Runtime.EXECUTABLE, null, false, false));
        add(new ActivitySpec(FOR_EACH, "For each", "Loops",
                "Runs the Body once per item of a list, then continues on Done.",
                List.of(new PortSpec("body", "Body", PortKind.REGION), new PortSpec("done", "Done", PortKind.FLOW)), null,
                List.of(field("items", "Items", FieldKind.EXPRESSION, true, "LIST", null),
                        field("itemVariable", "Item variable", FieldKind.IDENTIFIER, true, null,
                                "Name of the current item, available inside the body only."),
                        dataType("itemType", "Item type", "ANY")),
                Runtime.EXECUTABLE, null, false, false));
        add(new ActivitySpec(WHILE, "While", "Loops",
                "Runs the Body while the condition is true, then continues on Done.",
                List.of(new PortSpec("body", "Body", PortKind.REGION), new PortSpec("done", "Done", PortKind.FLOW)), null,
                List.of(field("condition", "Condition", FieldKind.EXPRESSION, true, "BOOLEAN", null),
                        new FieldSpec("maxIterations", "Maximum iterations", FieldKind.INTEGER, true, null, null, 1000L,
                                "The workflow fails when the loop would run more often than this (1 to 100000).")),
                Runtime.EXECUTABLE, null, false, false));
        add(new ActivitySpec(PARALLEL, "Parallel", "Control",
                "Runs every branch, waits for all of them, then continues on Next. A variable may be set in at most one branch.",
                List.of(NEXT), "branches",
                List.of(new FieldSpec("branches", "Branches", FieldKind.INTEGER, true, null, null, 2L,
                        "Number of branches (2 to " + MAX_PARALLEL_BRANCHES + ").")),
                Runtime.EXECUTABLE,
                "Executions overlap the branches' waits (timers, approvals); computation runs one branch after another. "
                        + "Debug runs execute branches strictly one after another.",
                false, false));
        add(new ActivitySpec(TRY_CATCH, "Try / catch", "Error handling",
                "Runs Try. If it fails, runs Catch with the error. Then continues on Next.",
                List.of(new PortSpec("try", "Try", PortKind.REGION), new PortSpec("catch", "Catch", PortKind.REGION), NEXT),
                null,
                List.of(field("errorVariable", "Error variable", FieldKind.IDENTIFIER, true, null,
                        "Inside Catch: an object with code, message and nodeId.")),
                Runtime.EXECUTABLE, null, false, false));
        add(new ActivitySpec(THROW, "Throw", "Error handling", "Fails with an error that an enclosing Try / catch can handle.",
                List.of(), null,
                List.of(field("code", "Error code", FieldKind.TEXT, true, null, "For example InvoiceNotFound."),
                        field("message", "Message", FieldKind.EXPRESSION, true, "STRING", null)),
                Runtime.EXECUTABLE, null, false, false));
        add(new ActivitySpec(DELAY, "Delay", "Flow", "Waits for a number of seconds.",
                List.of(NEXT), null,
                List.of(field("seconds", "Seconds", FieldKind.EXPRESSION, true, "INTEGER", "0 to 31536000.")),
                Runtime.EXECUTABLE, "Executions wait durably, across restarts. Debug runs do not wait; they record the delay "
                        + "and continue.", false, false));
        add(new ActivitySpec(INVOKE_WORKFLOW, "Run sub-workflow", "Reuse",
                "Runs a published version of another automation's workflow and returns its outputs.",
                List.of(NEXT), null,
                List.of(field("automationId", "Automation", FieldKind.AUTOMATION_REF, true, null, null),
                        field("version", "Version", FieldKind.INTEGER, true, null,
                                "A published version number. Versions are pinned so a run is reproducible."),
                        field("inputs", "Inputs", FieldKind.INPUT_MAPPINGS, false, null, null),
                        field("outputs", "Store outputs", FieldKind.RESULT_MAPPINGS, false, null, null)),
                Runtime.EXECUTABLE, null, true, true));
        add(new ActivitySpec(HTTP_REQUEST, "API request", "Integration", "Calls an HTTP API and stores the response.",
                List.of(NEXT), null,
                List.of(select("method", "Method", List.of("GET", "POST", "PUT", "PATCH", "DELETE"), "GET"),
                        field("url", "URL", FieldKind.EXPRESSION, true, "STRING", "Must use https."),
                        field("headers", "Headers", FieldKind.HEADERS, false, null, null),
                        field("body", "Body", FieldKind.EXPRESSION, false, null, "Sent as JSON."),
                        field("credential", "Credential", FieldKind.CREDENTIAL_REF, false, null,
                                "A credential declared on the workflow; sent as a bearer token."),
                        field("responseVariable", "Store response in", FieldKind.VARIABLE_REF, false, null,
                                "An OBJECT or ANY variable; receives {status, headers, body}.")),
                Runtime.DESIGN_ONLY,
                "Runs with the connector platform (Phase 5), which adds egress controls and the secret store.",
                true, true));
        add(new ActivitySpec(HUMAN_APPROVAL, "Human approval", "People",
                "Waits until a member of a role approves or rejects.",
                List.of(new PortSpec("approved", "Approved", PortKind.FLOW), new PortSpec("rejected", "Rejected", PortKind.FLOW)),
                null,
                List.of(field("title", "Title", FieldKind.EXPRESSION, true, "STRING", null),
                        field("instructions", "Instructions", FieldKind.MULTILINE_TEXT, false, null, null),
                        field("assigneeRoleId", "Approver role", FieldKind.ROLE_REF, true, null, null),
                        field("commentVariable", "Store comment in", FieldKind.VARIABLE_REF, false, null,
                                "A STRING or ANY variable.")),
                Runtime.EXECUTABLE,
                "Executions wait durably until a member of the approver role decides (or the timeout passes). "
                        + "Debug runs stop here because they cannot wait for a person.",
                false, true));
        addAutomationActivities();
    }

    private void addAutomationActivities() {
        add(new ActivitySpec(BROWSER_ACTIONS, "Browser actions", "Automation",
                "Runs browser steps on a registered worker, in a fresh browser, and keeps screenshots as evidence.",
                List.of(NEXT), null,
                List.of(field("startUrl", "Start URL", FieldKind.EXPRESSION, true, "STRING", "http or https."),
                        field("steps", "Steps", FieldKind.BROWSER_STEPS, true, null,
                                "Up to 100 steps. Selectors are Playwright selectors, values are expressions."),
                        select("browser", "Browser", List.of("chrome", "msedge"), "chrome"),
                        select("display", "Display", List.of("headless", "visible"), "headless"),
                        field("pool", "Worker pool", FieldKind.TEXT, false, null,
                                "Only workers of this pool take the task. Empty: any pool."),
                        field("resultVariable", "Store result in", FieldKind.VARIABLE_REF, false, null,
                                "An OBJECT or ANY variable; receives {extracted, url, title}.")),
                Runtime.EXECUTABLE,
                "Runs on a registered worker with the browser capability. Debug runs stop here because they have no"
                        + " workers.",
                true, true));
    }

    private static Map<String, List<Boolean>> browserStepActions() {
        // action -> [needs selector, needs value]
        Map<String, List<Boolean>> m = new LinkedHashMap<>();
        m.put("goto", List.of(false, true));
        m.put("click", List.of(true, false));
        m.put("fill", List.of(true, true));
        m.put("select", List.of(true, true));
        m.put("check", List.of(true, false));
        m.put("press", List.of(true, true));
        m.put("waitFor", List.of(true, false));
        m.put("expectText", List.of(true, true));
        m.put("expectVisible", List.of(true, false));
        m.put("extractText", List.of(true, false));
        m.put("screenshot", List.of(false, false));
        return java.util.Collections.unmodifiableMap(m);
    }

    public List<ActivitySpec> all() {
        return List.copyOf(specs.values());
    }

    public Optional<ActivitySpec> find(String type) {
        return Optional.ofNullable(specs.get(type));
    }

    /** Output ports of a node, including ports defined by its configuration (Switch cases, Parallel branches). */
    public List<PortSpec> ports(Node node) {
        ActivitySpec spec = specs.get(node.type());
        if (spec == null) {
            return List.of();
        }
        List<PortSpec> ports = new ArrayList<>();
        if ("cases".equals(spec.dynamicPorts())) {
            for (Map<String, Object> c : Config.list(node, "cases")) {
                Object port = c.get("port");
                if (port instanceof String p && !p.isBlank()) {
                    ports.add(new PortSpec(p, p, PortKind.FLOW));
                }
            }
        }
        if ("branches".equals(spec.dynamicPorts())) {
            long count = Config.integer(node, "branches").orElse(2L);
            for (int i = 1; i <= Math.min(count, MAX_PARALLEL_BRANCHES); i++) {
                ports.add(new PortSpec("branch-" + i, "Branch " + i, PortKind.REGION));
            }
        }
        ports.addAll(spec.ports());
        return ports;
    }

    private void add(ActivitySpec spec) {
        specs.put(spec.type(), spec);
    }

    private static FieldSpec field(String name, String label, FieldKind kind, boolean required, String expectedType,
                                   String help) {
        return new FieldSpec(name, label, kind, required, expectedType, null, null, help);
    }

    private static FieldSpec select(String name, String label, List<String> options, String defaultValue) {
        return new FieldSpec(name, label, FieldKind.SELECT, true, null, options, defaultValue, null);
    }

    private static FieldSpec dataType(String name, String label, String defaultValue) {
        return new FieldSpec(name, label, FieldKind.DATA_TYPE, false, null,
                List.of("STRING", "INTEGER", "NUMBER", "BOOLEAN", "LIST", "OBJECT", "ANY"), defaultValue, null);
    }

    /** Typed access to node configuration values. */
    public static final class Config {
        private Config() {
        }

        public static String string(Node node, String key) {
            Object v = node.config().get(key);
            return v instanceof String s ? s : "";
        }

        public static Optional<Long> integer(Node node, String key) {
            Object v = node.config().get(key);
            return v instanceof Long l ? Optional.of(l) : Optional.empty();
        }

        @SuppressWarnings("unchecked")
        public static List<Map<String, Object>> list(Node node, String key) {
            Object v = node.config().get(key);
            if (!(v instanceof List<?> list)) {
                return List.of();
            }
            List<Map<String, Object>> out = new ArrayList<>();
            for (Object item : list) {
                if (item instanceof Map<?, ?> m) {
                    out.add((Map<String, Object>) m);
                }
            }
            return out;
        }

        /** A map of string to string (mappings); non-string values are skipped. */
        public static Map<String, String> mapping(Node node, String key) {
            Object v = node.config().get(key);
            Map<String, String> out = new LinkedHashMap<>();
            if (v instanceof Map<?, ?> m) {
                m.forEach((k, val) -> {
                    if (val instanceof String s) {
                        out.put(String.valueOf(k), s);
                    }
                });
            }
            return out;
        }
    }
}
