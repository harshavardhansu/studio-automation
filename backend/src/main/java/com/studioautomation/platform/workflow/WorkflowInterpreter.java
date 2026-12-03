package com.studioautomation.platform.workflow;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.UUID;

import com.studioautomation.platform.workflow.ActivityCatalog.ActivitySpec;
import com.studioautomation.platform.workflow.ActivityCatalog.Config;
import com.studioautomation.platform.workflow.ExpressionEngine.Compiled;
import com.studioautomation.platform.workflow.ExpressionEngine.ExpressionException;
import com.studioautomation.platform.workflow.WorkflowDefinition.Argument;
import com.studioautomation.platform.workflow.WorkflowDefinition.Node;
import com.studioautomation.platform.workflow.WorkflowDefinition.Parameter;
import com.studioautomation.platform.workflow.WorkflowDefinition.RetryPolicy;
import com.studioautomation.platform.workflow.WorkflowDefinition.Variable;
import com.studioautomation.platform.workflow.WorkflowEnvironment.SubWorkflow;

/**
 * Interprets a workflow definition in memory. Used by Studio debug runs: no state is persisted,
 * delays and retry intervals are not waited for, parallel branches run one after another, and
 * activities whose runtime belongs to a later phase stop the run with an explanation.
 *
 * <p>Breakpoints are stateless: a run stops before the (n+1)-th breakpoint hit when asked to
 * skip n hits. Because debug runs are deterministic (no clock, no external calls), "continue"
 * re-runs from the start with a higher skip count and reaches the same state.
 */
public final class WorkflowInterpreter {

    private final ActivityCatalog catalog;
    private final ExpressionEngine expressions;
    private final WorkflowValidator validator;

    public WorkflowInterpreter(ActivityCatalog catalog, ExpressionEngine expressions, WorkflowValidator validator) {
        this.catalog = catalog;
        this.expressions = expressions;
        this.validator = validator;
    }

    public record Limits(int maxSteps, long maxMillis, int maxDepth) {
        public static final Limits DEBUG = new Limits(2000, 10_000, 5);
    }

    public record Options(UUID environmentId, Set<String> breakpoints, int skipBreakpointHits, Limits limits) {
        public Options {
            breakpoints = breakpoints == null ? Set.of() : Set.copyOf(breakpoints);
            limits = limits == null ? Limits.DEBUG : limits;
        }
    }

    public enum Status { COMPLETED, FAILED, PAUSED }

    /** RUNNING: an enclosing activity (loop, branch, try) that was still running when the run paused. */
    public enum StepStatus { COMPLETED, FAILED, SKIPPED, PAUSED, RUNNING }

    public record Failure(String code, String message, String nodeId) {
    }

    public record Pause(String nodeId, int breakpointHit) {
    }

    /**
     * One executed activity.
     *
     * @param depth     0 for the workflow itself, 1+ inside sub-workflows
     * @param workflow  "main" or "&lt;automation&gt; v&lt;n&gt;" for sub-workflows
     * @param context   enclosing loop iterations and branches, outermost first
     * @param port      the output taken next, if any
     * @param variables visible variables after the activity ran
     */
    public record Step(int sequence, int depth, String workflow, String nodeId, String nodeType, String label,
                       StepStatus status, String context, String port, String detail, Map<String, Object> variables,
                       Failure error, long durationMicros) {
    }

    public record LogEntry(int sequence, int depth, String nodeId, String level, String message) {
    }

    public record Trace(Status status, Map<String, Object> outputs, Failure error, Pause pausedAt, List<Step> steps,
                        List<LogEntry> logs, long durationMillis) {
    }

    /** Runs a definition. The definition must have passed validation. */
    public Trace run(WorkflowDefinition definition, Map<String, Object> inputs, WorkflowEnvironment environment,
                     Options options) {
        Run run = new Run(environment, options);
        try {
            Frame frame = run.frame(definition, 0, "main");
            run.initialize(frame, inputs == null ? Map.of() : inputs);
            Map<String, Object> outputs = run.execute(frame);
            return run.trace(Status.COMPLETED, outputs, null, null);
        } catch (Fault f) {
            return run.trace(Status.FAILED, null, f.failure, null);
        } catch (Stop s) {
            return run.trace(Status.FAILED, null, s.failure, null);
        } catch (PauseSignal p) {
            return run.trace(Status.PAUSED, null, null, new Pause(p.nodeId, p.hit));
        }
    }

    /** An error the workflow can catch with Try / catch. */
    private static final class Fault extends RuntimeException {
        final Failure failure;

        Fault(String code, String message, String nodeId) {
            super(message, null, false, false);
            this.failure = new Failure(code, message, nodeId);
        }
    }

    /** Stops the run regardless of Try / catch (limits, unavailable runtime, invalid input). */
    private static final class Stop extends RuntimeException {
        final Failure failure;

        Stop(String code, String message, String nodeId) {
            super(message, null, false, false);
            this.failure = new Failure(code, message, nodeId);
        }
    }

    private static final class PauseSignal extends RuntimeException {
        final String nodeId;
        final int hit;

        PauseSignal(String nodeId, int hit) {
            super(null, null, false, false);
            this.nodeId = nodeId;
            this.hit = hit;
        }
    }

    private static final class EndSignal extends RuntimeException {
        final Map<String, Object> outputs;

        EndSignal(Map<String, Object> outputs) {
            super(null, null, false, false);
            this.outputs = outputs;
        }
    }

    /** One workflow being executed (the main one or a sub-workflow). */
    private static final class Frame {
        final WorkflowDefinition definition;
        final WorkflowGraph graph;
        final int depth;
        final String name;
        final Map<String, Object> globals = new LinkedHashMap<>();
        final Map<String, Compiled> compiled = new HashMap<>();

        Frame(WorkflowDefinition definition, WorkflowGraph graph, int depth, String name) {
            this.definition = definition;
            this.graph = graph;
            this.depth = depth;
            this.name = name;
        }
    }

    /** Variables introduced by enclosing containers plus a human-readable description of where we are. */
    private record Locals(Map<String, Object> values, String context) {
        static final Locals NONE = new Locals(Map.of(), "");

        Locals with(String name, Object value, String label) {
            Map<String, Object> v = new LinkedHashMap<>(values);
            if (name != null) {
                v.put(name, value);
            }
            return new Locals(v, context.isEmpty() ? label : context + " › " + label);
        }
    }

    private final class Run {
        final WorkflowEnvironment environment;
        final Options options;
        final long startedNanos = System.nanoTime();
        final List<Step> steps = new ArrayList<>();
        final List<LogEntry> logs = new ArrayList<>();
        int breakpointHits;

        Run(WorkflowEnvironment environment, Options options) {
            this.environment = environment;
            this.options = options;
        }

        Frame frame(WorkflowDefinition definition, int depth, String name) {
            WorkflowValidator.Result result = validator.validate(definition, environment);
            if (!result.valid()) {
                throw new Stop("InvalidDefinition", (depth == 0 ? "The workflow" : name) + " has validation errors: "
                        + result.errors().getFirst().message(), result.errors().getFirst().nodeId());
            }
            return new Frame(definition, result.graph(), depth, name);
        }

        void initialize(Frame frame, Map<String, Object> inputs) {
            WorkflowDefinition d = frame.definition;
            for (String name : inputs.keySet()) {
                if (d.inputArguments().stream().noneMatch(a -> a.name().equals(name))) {
                    throw new Stop("InvalidInput", frame.name + " has no IN argument '" + name + "'.", null);
                }
            }
            for (Argument a : d.inputArguments()) {
                Object value;
                if (inputs.containsKey(a.name()) && inputs.get(a.name()) != null) {
                    value = coerce(a.type(), Values.normalize(inputs.get(a.name())), "Input '" + a.name() + "'", null, true);
                } else if (a.defaultValue() != null) {
                    value = coerce(a.type(), a.defaultValue(), "Default of '" + a.name() + "'", null, true);
                } else if (a.required()) {
                    throw new Stop("InvalidInput", "Input '" + a.name() + "' is required.", null);
                } else {
                    value = a.type().defaultValue();
                }
                if (!a.constraint().isBlank()) {
                    Object ok = evaluateWith(a.constraint(), Map.of("value", a.type()), Map.of("value", value), null, true);
                    if (!Boolean.TRUE.equals(ok)) {
                        throw new Stop("InvalidInput", "Input '" + a.name() + "' does not satisfy its constraint: "
                                + a.constraint(), null);
                    }
                }
                frame.globals.put(a.name(), value);
            }
            for (Parameter p : d.parameters()) {
                Object value = environment.configurationValue(p.configKey(), options.environmentId())
                        .orElseThrow(() -> new Stop("MissingConfiguration", "Parameter '" + p.name()
                                + "' needs configuration key '" + p.configKey() + "', which has no value for the selected "
                                + "environment.", null));
                frame.globals.put("params." + p.name(), coerce(p.type(), Values.normalize(value),
                        "Parameter '" + p.name() + "'", null, true));
            }
            Map<String, DataType> initialScope = new LinkedHashMap<>();
            d.inputArguments().forEach(a -> initialScope.put(a.name(), a.type()));
            d.parameters().forEach(p -> initialScope.put("params." + p.name(), p.type()));
            Map<String, Object> initialValues = new LinkedHashMap<>(frame.globals);
            for (Variable v : d.variables()) {
                Object value = v.initialValue().isBlank() ? v.type().defaultValue()
                        : coerce(v.type(), evaluateWith(v.initialValue(), initialScope, initialValues, null, true),
                                "Initial value of '" + v.name() + "'", null, true);
                frame.globals.put(v.name(), value);
            }
        }

        Map<String, Object> execute(Frame frame) {
            try {
                runPath(frame, frame.graph.startId().orElseThrow(), Locals.NONE);
                return Map.of();
            } catch (EndSignal end) {
                return end.outputs;
            }
        }

        void runPath(Frame frame, String nodeId, Locals locals) {
            String current = nodeId;
            while (current != null) {
                Node node = frame.graph.nodes().get(current);
                String port = step(frame, node, locals);
                current = port == null ? null : frame.graph.next(node.id(), port).orElse(null);
            }
        }

        void runRegion(Frame frame, Node container, String port, Locals locals) {
            frame.graph.next(container.id(), port).ifPresent(first -> runPath(frame, first, locals));
        }

        /** Executes one activity and returns the output port to continue on (null: path ends). */
        String step(Frame frame, Node node, Locals locals) {
            checkLimits(node);
            if (frame.depth == 0 && options.breakpoints().contains(node.id())) {
                breakpointHits++;
                if (breakpointHits > options.skipBreakpointHits()) {
                    record(frame, node, locals, StepStatus.PAUSED, null, "Paused at breakpoint (hit " + breakpointHits + ")",
                            null, 0);
                    throw new PauseSignal(node.id(), breakpointHits);
                }
            }
            long started = System.nanoTime();
            int index = steps.size();
            try {
                Outcome outcome = perform(frame, node, locals, index);
                record(frame, node, locals, outcome.status, outcome.port, outcome.detail, null, started, index);
                return outcome.port;
            } catch (Fault f) {
                record(frame, node, locals, StepStatus.FAILED, null, null, f.failure, started, index);
                throw f;
            } catch (Stop s) {
                if (s.failure.nodeId() != null && s.failure.nodeId().equals(node.id())) {
                    record(frame, node, locals, StepStatus.FAILED, null, null, s.failure, started, index);
                }
                throw s;
            } catch (EndSignal end) {
                record(frame, node, locals, StepStatus.COMPLETED, null, "Workflow finished", null, started, index);
                throw end;
            } catch (PauseSignal pause) {
                if (!pause.nodeId.equals(node.id()) || index < steps.size() - 1) {
                    record(frame, node, locals, StepStatus.RUNNING, null, "Running when the debug run paused", null,
                            started, index);
                }
                throw pause;
            }
        }

        record Outcome(StepStatus status, String port, String detail) {
            static Outcome next(String detail) {
                return new Outcome(StepStatus.COMPLETED, "next", detail);
            }
        }

        Outcome perform(Frame frame, Node node, Locals locals, int stepIndex) {
            String label = node.displayName();
            switch (node.type()) {
                case ActivityCatalog.START -> {
                    return Outcome.next("Started");
                }
                case ActivityCatalog.END -> {
                    Map<String, Object> outputs = new LinkedHashMap<>();
                    Map<String, String> mappings = Config.mapping(node, "outputs");
                    for (Argument out : frame.definition.outputArguments()) {
                        String expr = mappings.get(out.name());
                        if (expr != null && !expr.isBlank()) {
                            outputs.put(out.name(), coerce(out.type(), evaluate(frame, node, expr, locals),
                                    "Output '" + out.name() + "'", node.id(), false));
                        }
                    }
                    throw new EndSignal(outputs);
                }
                case ActivityCatalog.ASSIGN -> {
                    List<String> details = new ArrayList<>();
                    for (Map<String, Object> a : Config.list(node, "assignments")) {
                        String name = (String) a.get("variable");
                        Variable variable = frame.definition.variables().stream()
                                .filter(v -> v.name().equals(name)).findFirst().orElseThrow();
                        Object value = coerce(variable.type(), evaluate(frame, node, (String) a.get("value"), locals),
                                "Variable '" + name + "'", node.id(), false);
                        frame.globals.put(name, value);
                        details.add(name + " = " + format(value));
                    }
                    return Outcome.next(String.join("; ", details));
                }
                case ActivityCatalog.LOG -> {
                    String message = (String) coerce(DataType.STRING, evaluate(frame, node, Config.string(node, "message"),
                            locals), "Log message", node.id(), false);
                    String level = Config.string(node, "level").isBlank() ? "INFO" : Config.string(node, "level");
                    logs.add(new LogEntry(stepIndex + 1, frame.depth, node.id(), level, message));
                    return Outcome.next("[" + level + "] " + message);
                }
                case ActivityCatalog.IF -> {
                    boolean condition = (Boolean) coerce(DataType.BOOLEAN,
                            evaluate(frame, node, Config.string(node, "condition"), locals), "Condition", node.id(), false);
                    return new Outcome(StepStatus.COMPLETED, condition ? "true" : "false", "Condition is " + condition);
                }
                case ActivityCatalog.SWITCH -> {
                    Object value = evaluate(frame, node, Config.string(node, "value"), locals);
                    for (Map<String, Object> c : Config.list(node, "cases")) {
                        Object match = evaluate(frame, node, (String) c.get("match"), locals);
                        if (equal(value, match)) {
                            return new Outcome(StepStatus.COMPLETED, (String) c.get("port"),
                                    "Value " + format(value) + " matched case '" + c.get("port") + "'");
                        }
                    }
                    return new Outcome(StepStatus.COMPLETED, "default", "Value " + format(value) + " matched no case");
                }
                case ActivityCatalog.FOR_EACH -> {
                    Object items = coerce(DataType.LIST, evaluate(frame, node, Config.string(node, "items"), locals),
                            "Items", node.id(), false);
                    List<?> list = (List<?>) items;
                    String itemVariable = Config.string(node, "itemVariable");
                    DataType itemType = WorkflowValidator.itemType(node);
                    int i = 0;
                    for (Object item : list) {
                        i++;
                        Object typed = coerce(itemType, item, "Item " + i + " of '" + label + "'", node.id(), false);
                        runRegion(frame, node, "body", locals.with(itemVariable, typed, label + " #" + i));
                    }
                    return new Outcome(StepStatus.COMPLETED, "done", list.size() + " item(s) processed");
                }
                case ActivityCatalog.WHILE -> {
                    long max = Config.integer(node, "maxIterations").orElse(1000L);
                    int iterations = 0;
                    String condition = Config.string(node, "condition");
                    while ((Boolean) coerce(DataType.BOOLEAN, evaluate(frame, node, condition, locals), "Condition",
                            node.id(), false)) {
                        if (++iterations > max) {
                            throw new Fault("LoopLimitExceeded", "'" + label + "' exceeded its maximum of " + max
                                    + " iterations.", node.id());
                        }
                        runRegion(frame, node, "body", locals.with(null, null, label + " #" + iterations));
                    }
                    return new Outcome(StepStatus.COMPLETED, "done", iterations + " iteration(s)");
                }
                case ActivityCatalog.PARALLEL -> {
                    long branches = Config.integer(node, "branches").orElse(2L);
                    for (int b = 1; b <= branches; b++) {
                        runRegion(frame, node, "branch-" + b, locals.with(null, null, label + " branch " + b));
                    }
                    return Outcome.next(branches + " branch(es) completed (run one after another in debug runs)");
                }
                case ActivityCatalog.TRY_CATCH -> {
                    try {
                        runRegion(frame, node, "try", locals.with(null, null, label + " try"));
                        return Outcome.next("Try completed without error");
                    } catch (Fault f) {
                        Map<String, Object> error = new LinkedHashMap<>();
                        error.put("code", f.failure.code());
                        error.put("message", f.failure.message());
                        error.put("nodeId", f.failure.nodeId());
                        runRegion(frame, node, "catch",
                                locals.with(Config.string(node, "errorVariable"), error, label + " catch"));
                        return Outcome.next("Caught " + f.failure.code() + ": " + f.failure.message());
                    }
                }
                case ActivityCatalog.THROW -> {
                    String message = (String) coerce(DataType.STRING, evaluate(frame, node, Config.string(node, "message"),
                            locals), "Message", node.id(), false);
                    throw new Fault(Config.string(node, "code"), message, node.id());
                }
                case ActivityCatalog.DELAY -> {
                    long seconds = (Long) coerce(DataType.INTEGER, evaluate(frame, node, Config.string(node, "seconds"),
                            locals), "Seconds", node.id(), false);
                    if (seconds < 0 || seconds > 31_536_000) {
                        throw new Fault("InvalidDelay", "Delay must be between 0 and 31536000 seconds, got " + seconds + ".",
                                node.id());
                    }
                    return new Outcome(StepStatus.SKIPPED, "next",
                            "Would wait " + seconds + " s; debug runs do not wait");
                }
                case ActivityCatalog.INVOKE_WORKFLOW -> {
                    return invoke(frame, node, locals);
                }
                default -> {
                    ActivitySpec spec = catalog.find(node.type()).orElseThrow();
                    throw new Stop("NotAvailableInDebugRun", spec.label() + " cannot run yet: " + spec.runtimeNote(), node.id());
                }
            }
        }

        Outcome invoke(Frame frame, Node node, Locals locals) {
            UUID automationId = UUID.fromString(Config.string(node, "automationId"));
            int version = Config.integer(node, "version").orElseThrow().intValue();
            if (frame.depth + 1 > options.limits().maxDepth()) {
                throw new Stop("DepthLimitExceeded", "Sub-workflows may nest at most " + options.limits().maxDepth()
                        + " levels deep.", node.id());
            }
            SubWorkflow sub = environment.subWorkflow(automationId, version)
                    .orElseThrow(() -> new Fault("SubWorkflowNotFound", "Version " + version
                            + " of the sub-workflow is not available.", node.id()));
            Map<String, Object> inputs = new LinkedHashMap<>();
            Config.mapping(node, "inputs").forEach((arg, expr) -> inputs.put(arg, evaluate(frame, node, expr, locals)));
            RetryPolicy retry = node.errorPolicy() == null ? null : node.errorPolicy().retry();
            int attempts = retry == null ? 1 : retry.maxAttempts();
            String name = sub.automationName() + " v" + version;
            Fault last = null;
            for (int attempt = 1; attempt <= attempts; attempt++) {
                Frame child = frame(sub.definition(), frame.depth + 1, name);
                try {
                    initializeChild(child, inputs, node);
                    Map<String, Object> outputs = execute(child);
                    List<String> details = new ArrayList<>();
                    Config.mapping(node, "outputs").forEach((variable, outArg) -> {
                        Variable v = frame.definition.variables().stream().filter(x -> x.name().equals(variable))
                                .findFirst().orElseThrow();
                        Object value = coerce(v.type(), outputs.get(outArg), "Output '" + outArg + "'", node.id(), false);
                        frame.globals.put(variable, value);
                        details.add(variable + " = " + format(value));
                    });
                    String retried = attempt > 1 ? " after " + attempt + " attempts" : "";
                    return Outcome.next("Ran " + name + retried + (details.isEmpty() ? "" : "; " + String.join("; ", details)));
                } catch (Fault f) {
                    last = f;
                }
            }
            throw new Fault("SubWorkflowFailed", name + " failed" + (attempts > 1 ? " after " + attempts + " attempts" : "")
                    + ": " + last.failure.message(), node.id());
        }

        void initializeChild(Frame child, Map<String, Object> inputs, Node caller) {
            try {
                initialize(child, inputs);
            } catch (Stop s) {
                throw new Fault(s.failure.code(), child.name + ": " + s.failure.message(), caller.id());
            }
        }

        Object evaluate(Frame frame, Node node, String expression, Locals locals) {
            String key = node.id() + "\u0000" + expression;
            Compiled compiled = frame.compiled.get(key);
            if (compiled == null) {
                try {
                    compiled = expressions.compile(expression,
                            WorkflowValidator.scope(frame.definition, frame.graph, node.id()));
                } catch (ExpressionException e) {
                    throw new Stop("InvalidExpression", e.getMessage(), node.id());
                }
                frame.compiled.put(key, compiled);
            }
            Map<String, Object> vars = new LinkedHashMap<>(frame.globals);
            vars.putAll(locals.values());
            try {
                return expressions.evaluate(compiled, vars);
            } catch (ExpressionException e) {
                throw new Fault("ExpressionError", e.getMessage(), node.id());
            }
        }

        Object evaluateWith(String expression, Map<String, DataType> scope, Map<String, Object> values, String nodeId,
                            boolean stop) {
            try {
                return expressions.evaluate(expressions.compile(expression, scope), values);
            } catch (ExpressionException e) {
                if (stop) {
                    throw new Stop("InvalidInput", e.getMessage(), nodeId);
                }
                throw new Fault("ExpressionError", e.getMessage(), nodeId);
            }
        }

        Object coerce(DataType type, Object value, String what, String nodeId, boolean stop) {
            try {
                return type.coerce(value);
            } catch (IllegalArgumentException e) {
                String message = what + ": " + e.getMessage() + ".";
                if (stop) {
                    throw new Stop("InvalidInput", message, nodeId);
                }
                throw new Fault("TypeError", message, nodeId);
            }
        }

        void checkLimits(Node node) {
            if (steps.size() >= options.limits().maxSteps()) {
                throw new Stop("StepLimitExceeded", "Debug runs stop after " + options.limits().maxSteps() + " steps.",
                        node.id());
            }
            if ((System.nanoTime() - startedNanos) / 1_000_000 > options.limits().maxMillis()) {
                throw new Stop("TimeLimitExceeded", "Debug runs stop after " + options.limits().maxMillis() / 1000
                        + " seconds.", node.id());
            }
        }

        void record(Frame frame, Node node, Locals locals, StepStatus status, String port, String detail, Failure error,
                    long startedNanos) {
            record(frame, node, locals, status, port, detail, error, startedNanos, steps.size());
        }

        void record(Frame frame, Node node, Locals locals, StepStatus status, String port, String detail, Failure error,
                    long startedNanos, int index) {
            Map<String, Object> variables = new LinkedHashMap<>(frame.globals);
            variables.putAll(locals.values());
            long micros = startedNanos == 0 ? 0 : (System.nanoTime() - startedNanos) / 1000;
            Step step = new Step(0, frame.depth, frame.name, node.id(), node.type(), node.displayName(), status,
                    locals.context(), port, detail, variables, error, micros);
            // Containers finish after their bodies; keep the step at the position where the activity began.
            steps.add(Math.min(index, steps.size()), step);
        }

        Trace trace(Status status, Map<String, Object> outputs, Failure error, Pause pause) {
            List<Step> numbered = new ArrayList<>(steps.size());
            for (int i = 0; i < steps.size(); i++) {
                Step s = steps.get(i);
                numbered.add(new Step(i + 1, s.depth(), s.workflow(), s.nodeId(), s.nodeType(), s.label(), s.status(),
                        s.context(), s.port(), s.detail(), s.variables(), s.error(), s.durationMicros()));
            }
            return new Trace(status, outputs, error, pause, numbered, List.copyOf(logs),
                    (System.nanoTime() - startedNanos) / 1_000_000);
        }
    }

    /** Equality as CEL defines it for plain values: numbers compare numerically. */
    static boolean equal(Object a, Object b) {
        if (a instanceof Number x && b instanceof Number y) {
            return x.doubleValue() == y.doubleValue();
        }
        return Objects.equals(a, b);
    }

    static String format(Object value) {
        String s = value instanceof String str ? "'" + str + "'" : String.valueOf(value);
        return s.length() <= 120 ? s : s.substring(0, 117) + "...";
    }
}
