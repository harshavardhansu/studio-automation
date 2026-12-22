package com.studioautomation.platform.workflow;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import java.util.UUID;
import java.util.regex.Pattern;

import dev.cel.common.types.CelType;

import com.studioautomation.platform.workflow.ActivityCatalog.ActivitySpec;
import com.studioautomation.platform.workflow.ActivityCatalog.Config;
import com.studioautomation.platform.workflow.ActivityCatalog.FieldSpec;
import com.studioautomation.platform.workflow.ExpressionEngine.Compiled;
import com.studioautomation.platform.workflow.ExpressionEngine.ExpressionException;
import com.studioautomation.platform.workflow.WorkflowDefinition.Argument;
import com.studioautomation.platform.workflow.WorkflowDefinition.Direction;
import com.studioautomation.platform.workflow.WorkflowDefinition.ErrorPolicy;
import com.studioautomation.platform.workflow.WorkflowDefinition.Node;
import com.studioautomation.platform.workflow.WorkflowDefinition.Parameter;
import com.studioautomation.platform.workflow.WorkflowDefinition.Variable;
import com.studioautomation.platform.workflow.WorkflowEnvironment.SubWorkflow;
import com.studioautomation.platform.workflow.WorkflowGraph.Region;

/**
 * Checks a workflow definition completely: structure, names, every expression (type-checked
 * against the variables in scope), activity settings, sub-workflow contracts and references to
 * tenant data. A definition with no ERROR issues can be published and interpreted.
 */
public final class WorkflowValidator {

    public static final Pattern IDENTIFIER = Pattern.compile("^[A-Za-z_][A-Za-z0-9_]{0,63}$");
    private static final Pattern PORT = Pattern.compile("^[A-Za-z][A-Za-z0-9_-]{0,31}$");
    private static final Pattern CONFIG_KEY = Pattern.compile("^[a-z][a-z0-9._-]{0,127}$");
    private static final Set<String> RESERVED = Set.of("true", "false", "null", "in", "as", "break", "const",
            "continue", "else", "for", "function", "if", "import", "let", "loop", "package", "namespace", "return",
            "var", "void", "while", "params", "value", "int", "uint", "double", "bool", "string", "bytes", "list",
            "map", "type", "dyn");
    private static final int MAX_SECONDS = 31_536_000;

    private final ActivityCatalog catalog;
    private final ExpressionEngine expressions;

    public WorkflowValidator(ActivityCatalog catalog, ExpressionEngine expressions) {
        this.catalog = catalog;
        this.expressions = expressions;
    }

    /** Validation result plus the analysed graph (reused by the interpreter). */
    public record Result(List<ValidationIssue> issues, WorkflowGraph graph) {
        public boolean valid() {
            return issues.stream().noneMatch(ValidationIssue::isError);
        }

        public List<ValidationIssue> errors() {
            return issues.stream().filter(ValidationIssue::isError).toList();
        }
    }

    public Result validate(WorkflowDefinition definition, WorkflowEnvironment environment) {
        WorkflowGraph graph = WorkflowGraph.analyze(definition, catalog);
        Run run = new Run(definition, graph, environment);
        run.issues.addAll(graph.issues());
        run.checkDeclarations();
        for (Node node : graph.nodes().values()) {
            if (graph.regionOf(node.id()).isPresent()) {
                run.checkNode(node);
            }
        }
        run.checkParallelWrites();
        return new Result(List.copyOf(run.issues), graph);
    }

    /** Variable types visible to expressions at a node: IN arguments, variables, params.*, enclosing loop items and caught errors. */
    public static Map<String, DataType> scope(WorkflowDefinition definition, WorkflowGraph graph, String nodeId) {
        Map<String, DataType> scope = globalScope(definition);
        graph.regionOf(nodeId).ifPresent(region -> scope.putAll(regionVariables(graph, region)));
        return scope;
    }

    static Map<String, DataType> globalScope(WorkflowDefinition definition) {
        Map<String, DataType> scope = new LinkedHashMap<>();
        definition.inputArguments().forEach(a -> scope.put(a.name(), a.type()));
        definition.variables().forEach(v -> scope.put(v.name(), v.type()));
        definition.parameters().forEach(p -> scope.put("params." + p.name(), p.type()));
        return scope;
    }

    /** Names introduced by enclosing containers, outermost first. */
    static Map<String, DataType> regionVariables(WorkflowGraph graph, Region region) {
        List<Region> chain = new ArrayList<>();
        for (Region r = region; r != null && !r.isRoot(); r = r.parent()) {
            chain.addFirst(r);
        }
        Map<String, DataType> vars = new LinkedHashMap<>();
        for (Region r : chain) {
            Node container = graph.nodes().get(r.containerNodeId());
            if (ActivityCatalog.FOR_EACH.equals(container.type()) && "body".equals(r.port())) {
                String name = Config.string(container, "itemVariable");
                if (!name.isBlank()) {
                    vars.put(name, itemType(container));
                }
            }
            if (ActivityCatalog.TRY_CATCH.equals(container.type()) && "catch".equals(r.port())) {
                String name = Config.string(container, "errorVariable");
                if (!name.isBlank()) {
                    vars.put(name, DataType.OBJECT);
                }
            }
        }
        return vars;
    }

    static DataType itemType(Node forEach) {
        try {
            String t = Config.string(forEach, "itemType");
            return t.isBlank() ? DataType.ANY : DataType.valueOf(t);
        } catch (IllegalArgumentException e) {
            return DataType.ANY;
        }
    }

    /** State of one validation. */
    private final class Run {
        final WorkflowDefinition definition;
        final WorkflowGraph graph;
        final WorkflowEnvironment environment;
        final List<ValidationIssue> issues = new ArrayList<>();
        final Map<String, Variable> variables = new HashMap<>();
        final Map<String, Argument> outArguments = new LinkedHashMap<>();
        final Set<String> credentials = new HashSet<>();
        final Map<String, Set<String>> writesByNode = new HashMap<>();

        Run(WorkflowDefinition definition, WorkflowGraph graph, WorkflowEnvironment environment) {
            this.definition = definition;
            this.graph = graph;
            this.environment = environment;
        }

        void checkDeclarations() {
            if (definition.description().length() > 4000) {
                error("description-too-long", "The description may be at most 4000 characters.", null, "description");
            }
            Set<String> names = new HashSet<>();
            for (Argument a : definition.arguments()) {
                if (checkName(a.name(), "argument", names, "arguments")) {
                    if (a.direction() == Direction.OUT) {
                        outArguments.put(a.name(), a);
                    }
                }
                if (a.direction() == Direction.IN && a.defaultValue() != null) {
                    try {
                        a.type().coerce(a.defaultValue());
                    } catch (IllegalArgumentException e) {
                        error("invalid-default", "Default of argument '" + a.name() + "': " + e.getMessage() + ".", null,
                                "arguments");
                    }
                }
                if (a.direction() == Direction.OUT && (a.defaultValue() != null || !a.constraint().isBlank())) {
                    error("out-argument-input-settings", "OUT argument '" + a.name()
                            + "' cannot have a default value or constraint; the End activity sets it.", null, "arguments");
                }
                if (!a.constraint().isBlank()) {
                    expression(a.constraint(), Map.of("value", a.type()), DataType.BOOLEAN, null,
                            "arguments", "Constraint of argument '" + a.name() + "'");
                }
            }
            for (Variable v : definition.variables()) {
                if (checkName(v.name(), "variable", names, "variables")) {
                    variables.put(v.name(), v);
                }
            }
            Map<String, DataType> initialScope = new LinkedHashMap<>();
            definition.inputArguments().forEach(a -> initialScope.put(a.name(), a.type()));
            definition.parameters().forEach(p -> initialScope.put("params." + p.name(), p.type()));
            for (Variable v : definition.variables()) {
                if (!v.initialValue().isBlank()) {
                    expression(v.initialValue(), initialScope, v.type(), null, "variables",
                            "Initial value of variable '" + v.name() + "'");
                }
            }
            Set<String> paramNames = new HashSet<>();
            for (Parameter p : definition.parameters()) {
                checkName(p.name(), "parameter", paramNames, "parameters");
                if (p.configKey() == null || !CONFIG_KEY.matcher(p.configKey()).matches()) {
                    error("invalid-config-key", "Parameter '" + p.name() + "' needs a configuration key (lowercase letters, "
                            + "digits, '.', '_' or '-').", null, "parameters");
                } else if (!environment.configurationKeyExists(p.configKey())) {
                    warning("unknown-config-key", "Parameter '" + p.name() + "' refers to configuration key '" + p.configKey()
                            + "', which is not defined in this tenant's configuration yet.", null, "parameters");
                }
            }
            for (var c : definition.credentials()) {
                checkName(c.name(), "credential", credentials, "credentials");
            }
            Integer timeout = definition.settings().timeoutSeconds();
            if (timeout != null && (timeout < 1 || timeout > MAX_SECONDS)) {
                error("invalid-timeout", "The workflow timeout must be between 1 second and 365 days.", null, "settings");
            }
            for (UUID roleId : definition.permissions().runnerRoleIds()) {
                if (!environment.roleExists(roleId)) {
                    error("unknown-role", "Permissions refer to a role that does not exist in this tenant (" + roleId + ").",
                            null, "permissions");
                }
            }
        }

        boolean checkName(String name, String what, Set<String> seen, String section) {
            if (name == null || !IDENTIFIER.matcher(name).matches()) {
                error("invalid-name", "The " + what + " name '" + name + "' must start with a letter or '_' and contain only "
                        + "letters, digits or '_' (max 64).", null, section);
                return false;
            }
            if (RESERVED.contains(name)) {
                error("reserved-name", "'" + name + "' is a reserved word and cannot be used as a " + what + " name.", null,
                        section);
                return false;
            }
            if (!seen.add(name)) {
                error("duplicate-name", "The name '" + name + "' is declared more than once.", null, section);
                return false;
            }
            return true;
        }

        void checkNode(Node node) {
            Optional<ActivitySpec> found = catalog.find(node.type());
            if (found.isEmpty()) {
                return;
            }
            ActivitySpec spec = found.get();
            for (String key : node.config().keySet()) {
                if (spec.field(key).isEmpty()) {
                    error("unknown-field", "'" + node.displayName() + "' has an unknown setting '" + key + "'.", node.id(), key);
                }
            }
            if (node.label().length() > 100) {
                error("label-too-long", "Labels may be at most 100 characters.", node.id(), null);
            }
            checkErrorPolicy(node, spec);
            Map<String, DataType> scope = scope(definition, graph, node.id());
            for (FieldSpec field : spec.fields()) {
                checkField(node, field, scope);
            }
            switch (node.type()) {
                case ActivityCatalog.END -> checkEnd(node, scope);
                case ActivityCatalog.SWITCH -> checkSwitch(node, scope);
                case ActivityCatalog.FOR_EACH -> checkScopedName(node, "itemVariable", scope, graph.regionFor(node.id(), "body"));
                case ActivityCatalog.TRY_CATCH -> checkScopedName(node, "errorVariable", scope, graph.regionFor(node.id(), "catch"));
                case ActivityCatalog.INVOKE_WORKFLOW -> checkInvoke(node, scope);
                default -> {
                }
            }
            if (ActivityCatalog.END.equals(node.type())) {
                for (Region r = graph.regionOf(node.id()).orElse(WorkflowGraph.ROOT); r != null && !r.isRoot(); r = r.parent()) {
                    if (ActivityCatalog.PARALLEL.equals(graph.nodes().get(r.containerNodeId()).type())) {
                        error("end-in-parallel", "End cannot be used inside a parallel branch; let the branch finish and "
                                + "end after Parallel.", node.id(), null);
                        break;
                    }
                }
            }
        }

        void checkField(Node node, FieldSpec field, Map<String, DataType> scope) {
            Object value = node.config().get(field.name());
            boolean missing = value == null || (value instanceof String s && s.isBlank())
                    || (value instanceof List<?> l && l.isEmpty());
            if (missing) {
                if (field.required() && field.defaultValue() == null) {
                    error("required", "'" + node.displayName() + "': " + field.label() + " is required.", node.id(), field.name());
                }
                return;
            }
            String where = "'" + node.displayName() + "' " + field.label();
            switch (field.kind()) {
                case EXPRESSION -> {
                    if (value instanceof String expr) {
                        DataType expected = field.expectedType() == null ? null : DataType.valueOf(field.expectedType());
                        expression(expr, scope, expected, node.id(), field.name(), where);
                    } else {
                        wrongType(node, field, "an expression (text)");
                    }
                }
                case TEXT, MULTILINE_TEXT -> {
                    if (!(value instanceof String s)) {
                        wrongType(node, field, "text");
                    } else if (s.length() > 4000) {
                        error("too-long", where + " may be at most 4000 characters.", node.id(), field.name());
                    }
                }
                case IDENTIFIER -> {
                    if (!(value instanceof String s) || !IDENTIFIER.matcher(s).matches() || RESERVED.contains(s)) {
                        error("invalid-name", where + " must be a valid name (letters, digits, '_'; not a reserved word).",
                                node.id(), field.name());
                    }
                }
                case VARIABLE_REF -> {
                    if (!(value instanceof String s) || !variables.containsKey(s)) {
                        error("unknown-variable", where + ": '" + value + "' is not a declared variable.", node.id(), field.name());
                    } else {
                        writesByNode.computeIfAbsent(node.id(), k -> new HashSet<>()).add(s);
                        checkVariableRefType(node, field, variables.get(s));
                    }
                }
                case INTEGER -> checkInteger(node, field, value);
                case SELECT -> {
                    if (!(value instanceof String s) || !field.options().contains(s)) {
                        error("invalid-option", where + " must be one of " + field.options() + ".", node.id(), field.name());
                    }
                }
                case DATA_TYPE -> {
                    if (!(value instanceof String s) || !field.options().contains(s)) {
                        error("invalid-type", where + " must be one of " + field.options() + ".", node.id(), field.name());
                    }
                }
                case ASSIGNMENTS -> checkAssignments(node, field, value, scope);
                case CASES, OUTPUT_MAPPINGS, INPUT_MAPPINGS, RESULT_MAPPINGS -> {
                    // checked with the whole activity (checkSwitch, checkEnd, checkInvoke)
                }
                case HEADERS -> checkHeaders(node, field, value, scope);
                case BROWSER_STEPS -> checkBrowserSteps(node, field, value, scope);
                case AUTOMATION_REF -> {
                    if (!(value instanceof String s) || parseUuid(s) == null) {
                        error("invalid-reference", where + " must reference an automation.", node.id(), field.name());
                    }
                }
                case ROLE_REF -> {
                    UUID id = value instanceof String s ? parseUuid(s) : null;
                    if (id == null || !environment.roleExists(id)) {
                        error("unknown-role", where + " must be a role of this tenant.", node.id(), field.name());
                    }
                }
                case CREDENTIAL_REF -> {
                    if (!(value instanceof String s) || !credentials.contains(s)) {
                        error("unknown-credential", where + ": '" + value + "' is not a credential declared on this workflow.",
                                node.id(), field.name());
                    }
                }
            }
        }

        void checkVariableRefType(Node node, FieldSpec field, Variable variable) {
            DataType required = switch (node.type()) {
                case ActivityCatalog.HTTP_REQUEST, ActivityCatalog.BROWSER_ACTIONS -> DataType.OBJECT;
                case ActivityCatalog.HUMAN_APPROVAL -> DataType.STRING;
                default -> null;
            };
            if (required != null && variable.type() != required && variable.type() != DataType.ANY) {
                error("variable-type", "'" + node.displayName() + "' " + field.label() + ": variable '" + variable.name()
                        + "' must be " + required + " or ANY.", node.id(), field.name());
            }
        }

        void checkInteger(Node node, FieldSpec field, Object value) {
            long min = 1;
            long max = Integer.MAX_VALUE;
            if ("maxIterations".equals(field.name())) {
                max = 100_000;
            } else if ("branches".equals(field.name())) {
                min = 2;
                max = ActivityCatalog.MAX_PARALLEL_BRANCHES;
            }
            if (!(value instanceof Long l) || l < min || l > max) {
                error("out-of-range", "'" + node.displayName() + "' " + field.label() + " must be a whole number from " + min
                        + " to " + max + ".", node.id(), field.name());
            }
        }

        void checkAssignments(Node node, FieldSpec field, Object value, Map<String, DataType> scope) {
            if (!(value instanceof List<?>)) {
                wrongType(node, field, "a list of assignments");
                return;
            }
            int i = 0;
            for (Map<String, Object> entry : Config.list(node, field.name())) {
                i++;
                Object target = entry.get("variable");
                Object expr = entry.get("value");
                if (!(target instanceof String name) || !variables.containsKey(name)) {
                    String hint = target instanceof String n && scope.containsKey(n)
                            ? " Arguments, parameters, loop items and caught errors are read-only." : "";
                    error("unknown-variable", "'" + node.displayName() + "' assignment " + i + ": '" + target
                            + "' is not a declared variable." + hint, node.id(), field.name());
                    continue;
                }
                writesByNode.computeIfAbsent(node.id(), k -> new HashSet<>()).add(name);
                if (!(expr instanceof String e) || e.isBlank()) {
                    error("required", "'" + node.displayName() + "' assignment " + i + " needs a value expression.",
                            node.id(), field.name());
                    continue;
                }
                expression(e, scope, variables.get(name).type(), node.id(), field.name(),
                        "'" + node.displayName() + "' assignment to '" + name + "'");
            }
        }

        void checkBrowserSteps(Node node, FieldSpec field, Object value, Map<String, DataType> scope) {
            if (!(value instanceof List<?> list)) {
                wrongType(node, field, "a list of steps");
                return;
            }
            String where = "'" + node.displayName() + "'";
            if (list.size() > ActivityCatalog.MAX_BROWSER_STEPS) {
                error("too-many-steps", where + " may have at most " + ActivityCatalog.MAX_BROWSER_STEPS + " steps.",
                        node.id(), field.name());
            }
            Set<String> names = new HashSet<>();
            int index = 0;
            for (Object item : list) {
                index++;
                String step = where + " step " + index;
                if (!(item instanceof Map<?, ?> s)) {
                    error("invalid-step", step + " is not a step.", node.id(), field.name());
                    continue;
                }
                Object action = s.get("action");
                List<Boolean> needs = action instanceof String a ? ActivityCatalog.BROWSER_STEP_ACTIONS.get(a) : null;
                if (needs == null) {
                    error("invalid-step", step + ": action must be one of " + ActivityCatalog.BROWSER_STEP_ACTIONS.keySet()
                            + ".", node.id(), field.name());
                    continue;
                }
                Object selector = s.get("selector");
                if (needs.get(0)) {
                    if (!(selector instanceof String sel) || sel.isBlank()) {
                        error("required", step + " (" + action + ") needs a selector.", node.id(), field.name());
                    } else if (sel.length() > 1000) {
                        error("too-long", step + ": the selector may be at most 1000 characters.", node.id(), field.name());
                    }
                }
                Object expr = s.get("value");
                if (needs.get(1)) {
                    if (expr instanceof String e && !e.isBlank()) {
                        expression(e, scope, DataType.STRING, node.id(), field.name(), step + " value");
                    } else {
                        error("required", step + " (" + action + ") needs a value.", node.id(), field.name());
                    }
                }
                if ("extractText".equals(action) || "screenshot".equals(action)) {
                    Object name = s.get("name");
                    if (!(name instanceof String n) || !IDENTIFIER.matcher(n).matches()) {
                        if ("extractText".equals(action) || name != null && !"".equals(name)) {
                            error("invalid-name", step + ": the name must be a valid name (letters, digits, '_').",
                                    node.id(), field.name());
                        }
                    } else if ("extractText".equals(action) && !names.add(n)) {
                        error("duplicate-name", step + ": '" + n + "' is extracted twice.", node.id(), field.name());
                    }
                }
            }
        }

        void checkHeaders(Node node, FieldSpec field, Object value, Map<String, DataType> scope) {
            if (!(value instanceof List<?>)) {
                wrongType(node, field, "a list of headers");
                return;
            }
            for (Map<String, Object> header : Config.list(node, field.name())) {
                Object name = header.get("name");
                Object expr = header.get("value");
                if (!(name instanceof String n) || !n.matches("^[A-Za-z0-9-]{1,100}$")) {
                    error("invalid-header", "'" + node.displayName() + "': header names may contain letters, digits and '-'.",
                            node.id(), field.name());
                } else if (n.equalsIgnoreCase("authorization")) {
                    error("header-secret", "'" + node.displayName() + "': set authentication with a credential, not an "
                            + "Authorization header.", node.id(), field.name());
                } else if (expr instanceof String e) {
                    expression(e, scope, DataType.STRING, node.id(), field.name(), "Header '" + n + "'");
                } else {
                    error("required", "'" + node.displayName() + "': header '" + n + "' needs a value.", node.id(), field.name());
                }
            }
        }

        void checkEnd(Node node, Map<String, DataType> scope) {
            Map<String, String> outputs = Config.mapping(node, "outputs");
            for (String name : outputs.keySet()) {
                if (!outArguments.containsKey(name)) {
                    error("unknown-output", "'" + node.displayName() + "' sets '" + name + "', which is not an OUT argument.",
                            node.id(), "outputs");
                }
            }
            for (Argument out : outArguments.values()) {
                String expr = outputs.get(out.name());
                if (expr == null || expr.isBlank()) {
                    if (out.required()) {
                        error("missing-output", "'" + node.displayName() + "' must set the required OUT argument '"
                                + out.name() + "'.", node.id(), "outputs");
                    }
                    continue;
                }
                expression(expr, scope, out.type(), node.id(), "outputs", "Output '" + out.name() + "'");
            }
        }

        void checkSwitch(Node node, Map<String, DataType> scope) {
            String value = Config.string(node, "value");
            List<Map<String, Object>> cases = Config.list(node, "cases");
            if (cases.size() > ActivityCatalog.MAX_SWITCH_CASES) {
                error("too-many-cases", "A Switch may have at most " + ActivityCatalog.MAX_SWITCH_CASES + " cases.",
                        node.id(), "cases");
            }
            Set<String> ports = new HashSet<>();
            int i = 0;
            for (Map<String, Object> c : cases) {
                i++;
                Object port = c.get("port");
                Object match = c.get("match");
                if (!(port instanceof String p) || !PORT.matcher(p).matches() || "default".equals(p)) {
                    error("invalid-case", "'" + node.displayName() + "' case " + i
                            + " needs an output name (letters, digits, '-' or '_'; not 'default').", node.id(), "cases");
                    continue;
                }
                if (!ports.add(p)) {
                    error("duplicate-case", "'" + node.displayName() + "' has two cases named '" + p + "'.", node.id(), "cases");
                }
                if (!(match instanceof String m) || m.isBlank()) {
                    error("required", "'" + node.displayName() + "' case '" + p + "' needs a match expression.", node.id(), "cases");
                    continue;
                }
                if (!value.isBlank()) {
                    // Compile "value == match" so incomparable types are caught at design time.
                    expression("(" + value + ") == (" + m + ")", scope, DataType.BOOLEAN, node.id(), "cases",
                            "'" + node.displayName() + "' case '" + p + "'");
                }
            }
        }

        void checkScopedName(Node node, String field, Map<String, DataType> scope, Region region) {
            String name = Config.string(node, field);
            if (name.isBlank()) {
                return;
            }
            if (scope.containsKey(name) || outArguments.containsKey(name)) {
                error("shadowed-name", "'" + node.displayName() + "': the name '" + name
                        + "' is already used by an argument, variable or enclosing activity.", node.id(), field);
            }
        }

        void checkInvoke(Node node, Map<String, DataType> scope) {
            UUID target = parseUuid(Config.string(node, "automationId"));
            Optional<Long> version = Config.integer(node, "version");
            if (target == null || version.isEmpty() || version.get() < 1) {
                return; // reported by the field checks
            }
            Optional<SubWorkflow> sub = environment.subWorkflow(target, version.get().intValue());
            if (sub.isEmpty()) {
                error("unknown-subworkflow", "'" + node.displayName() + "': version " + version.get()
                        + " of the selected automation is not published, is retired, or is not visible to you.",
                        node.id(), "version");
                return;
            }
            WorkflowDefinition callee = sub.get().definition();
            Map<String, Argument> calleeIn = new LinkedHashMap<>();
            callee.inputArguments().forEach(a -> calleeIn.put(a.name(), a));
            Map<String, Argument> calleeOut = new LinkedHashMap<>();
            callee.outputArguments().forEach(a -> calleeOut.put(a.name(), a));

            Map<String, String> inputs = Config.mapping(node, "inputs");
            for (var entry : inputs.entrySet()) {
                Argument arg = calleeIn.get(entry.getKey());
                if (arg == null) {
                    error("unknown-input", "'" + node.displayName() + "': '" + sub.get().automationName() + "' v"
                            + version.get() + " has no IN argument '" + entry.getKey() + "'.", node.id(), "inputs");
                } else if (entry.getValue().isBlank()) {
                    error("required", "'" + node.displayName() + "': input '" + entry.getKey() + "' needs an expression.",
                            node.id(), "inputs");
                } else {
                    expression(entry.getValue(), scope, arg.type(), node.id(), "inputs", "Input '" + entry.getKey() + "'");
                }
            }
            for (Argument arg : calleeIn.values()) {
                if (arg.required() && arg.defaultValue() == null && !inputs.containsKey(arg.name())) {
                    error("missing-input", "'" + node.displayName() + "' must supply the required input '" + arg.name() + "'.",
                            node.id(), "inputs");
                }
            }
            Map<String, String> outputs = Config.mapping(node, "outputs");
            for (var entry : outputs.entrySet()) {
                Variable variable = variables.get(entry.getKey());
                Argument out = calleeOut.get(entry.getValue());
                if (variable == null) {
                    error("unknown-variable", "'" + node.displayName() + "': '" + entry.getKey() + "' is not a declared variable.",
                            node.id(), "outputs");
                } else if (out == null) {
                    error("unknown-output", "'" + node.displayName() + "': the sub-workflow has no OUT argument '"
                            + entry.getValue() + "'.", node.id(), "outputs");
                } else {
                    writesByNode.computeIfAbsent(node.id(), k -> new HashSet<>()).add(variable.name());
                    if (!compatible(variable.type(), out.type())) {
                        error("type-mismatch", "'" + node.displayName() + "': OUT argument '" + out.name() + "' is "
                                + out.type() + " but variable '" + variable.name() + "' is " + variable.type() + ".",
                                node.id(), "outputs");
                    }
                }
            }
        }

        void checkErrorPolicy(Node node, ActivitySpec spec) {
            ErrorPolicy policy = node.errorPolicy();
            if (policy == null) {
                return;
            }
            if (policy.timeoutSeconds() != null) {
                if (!spec.supportsTimeout()) {
                    error("timeout-not-supported", spec.label() + " does not support a timeout.", node.id(), "errorPolicy");
                } else if (policy.timeoutSeconds() < 1 || policy.timeoutSeconds() > MAX_SECONDS) {
                    error("invalid-timeout", "Timeout must be between 1 second and 365 days.", node.id(), "errorPolicy");
                }
            }
            if (policy.retry() != null) {
                var r = policy.retry();
                if (!spec.supportsRetry()) {
                    error("retry-not-supported", spec.label() + " does not support retries.", node.id(), "errorPolicy");
                } else if (r.maxAttempts() < 1 || r.maxAttempts() > 10 || r.initialIntervalSeconds() < 0
                        || r.initialIntervalSeconds() > 3600 || r.backoffCoefficient() < 1 || r.backoffCoefficient() > 10) {
                    error("invalid-retry", "Retry needs 1–10 attempts, an interval of 0–3600 seconds and a backoff "
                            + "coefficient of 1–10.", node.id(), "errorPolicy");
                }
            }
        }

        /** A variable may be set in at most one branch of a Parallel, so the result does not depend on timing. */
        void checkParallelWrites() {
            for (Node node : graph.nodes().values()) {
                if (!ActivityCatalog.PARALLEL.equals(node.type())) {
                    continue;
                }
                Map<String, String> writer = new HashMap<>();
                Set<String> reported = new HashSet<>();
                for (var port : catalog.ports(node)) {
                    Region branch = graph.regionFor(node.id(), port.name());
                    if (branch == null) {
                        continue;
                    }
                    for (var entry : writesByNode.entrySet()) {
                        Region r = graph.regionOf(entry.getKey()).orElse(null);
                        if (r == null || !WorkflowGraph.within(r, branch)) {
                            continue;
                        }
                        for (String variable : entry.getValue()) {
                            String previous = writer.putIfAbsent(variable, port.name());
                            if (previous != null && !previous.equals(port.name()) && reported.add(variable)) {
                                error("parallel-write-conflict", "Variable '" + variable + "' is set in more than one branch of '"
                                        + node.displayName() + "'. Set it in one branch only, or after the branches finish.",
                                        node.id(), null);
                            }
                        }
                    }
                }
            }
        }

        void expression(String expr, Map<String, DataType> scope, DataType expected, String nodeId, String field,
                        String where) {
            try {
                Compiled compiled = expressions.compile(expr, scope);
                CelType type = compiled.resultType();
                if (expected != null && !expected.acceptsStatic(type)) {
                    error("type-mismatch", where + " must produce " + expected.describe() + " but produces " + type.name()
                            + ".", nodeId, field);
                }
            } catch (ExpressionException e) {
                error("invalid-expression", where + ": " + e.getMessage(), nodeId, field);
            }
        }

        void wrongType(Node node, FieldSpec field, String expected) {
            error("invalid-setting", "'" + node.displayName() + "' " + field.label() + " must be " + expected + ".", node.id(),
                    field.name());
        }

        void error(String code, String message, String nodeId, String field) {
            issues.add(ValidationIssue.error(code, message, nodeId, field));
        }

        void warning(String code, String message, String nodeId, String field) {
            issues.add(ValidationIssue.warning(code, message, nodeId, field));
        }
    }

    /** Whether a value of type {@code from} can be stored in {@code to}. */
    static boolean compatible(DataType to, DataType from) {
        return to == from || to == DataType.ANY || from == DataType.ANY || (to == DataType.NUMBER && from == DataType.INTEGER);
    }

    static UUID parseUuid(String s) {
        try {
            return s == null || s.isBlank() ? null : UUID.fromString(s);
        } catch (IllegalArgumentException e) {
            return null;
        }
    }
}
