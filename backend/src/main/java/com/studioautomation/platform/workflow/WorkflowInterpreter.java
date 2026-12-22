package com.studioautomation.platform.workflow;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Optional;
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
 * Interprets a workflow definition. The same interpreter serves two purposes:
 *
 * <ul>
 *   <li><b>Debug runs</b> (no {@link ExecutionHost}): in memory, nothing persisted, delays and retry
 *       intervals are not waited for, parallel branches run one after another, human approvals and
 *       activities whose runtime belongs to a later phase stop the run with an explanation.</li>
 *   <li><b>Executions</b> (with a host, ADR-0006): delays, retry intervals, approvals and deadlines
 *       become durable waits answered by the host from stored history. The engine replays the
 *       definition from the start on every advance; an unresolved wait suspends its path, and a
 *       Parallel keeps running its other branches so their waits overlap.</li>
 * </ul>
 *
 * <p>Breakpoints are stateless: a run stops before the (n+1)-th breakpoint hit when asked to
 * skip n hits. Because runs are deterministic (no clock, no external calls), "continue"
 * re-runs from the start with a higher skip count and reaches the same state.
 *
 * <p>Every step and wait has a structural key: the chain of sub-workflow calls (with attempt
 * numbers), the enclosing loop iterations and branches, and the node id. It does not depend on
 * the order in which branches reach their waits, so it is stable across replays.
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
        /** Per replay of a durable execution (ADR-0006). */
        public static final Limits EXECUTION = new Limits(50_000, 30_000, 5);
    }

    /** @param host null for debug runs; the engine's durable host for executions */
    public record Options(UUID environmentId, Set<String> breakpoints, int skipBreakpointHits, Limits limits,
                          ExecutionHost host) {
        public Options {
            breakpoints = breakpoints == null ? Set.of() : Set.copyOf(breakpoints);
            limits = limits == null ? (host == null ? Limits.DEBUG : Limits.EXECUTION) : limits;
        }

        public Options(UUID environmentId, Set<String> breakpoints, int skipBreakpointHits, Limits limits) {
            this(environmentId, breakpoints, skipBreakpointHits, limits, null);
        }

        public static Options execution(UUID environmentId, ExecutionHost host) {
            return new Options(environmentId, Set.of(), 0, Limits.EXECUTION, host);
        }
    }

    /** SUSPENDED: an execution is waiting for at least one durable wait (never for debug runs). */
    public enum Status { COMPLETED, FAILED, PAUSED, SUSPENDED }

    /**
     * RUNNING: an enclosing activity (loop, branch, try) that was still running when the run paused
     * or suspended. WAITING: the activity itself waits for a timer or a person.
     */
    public enum StepStatus { COMPLETED, FAILED, SKIPPED, PAUSED, RUNNING, WAITING }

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
     * @param key       structural key, unique within the run and stable across replays
     */
    public record Step(int sequence, int depth, String workflow, String nodeId, String nodeType, String label,
                       StepStatus status, String context, String port, String detail, Map<String, Object> variables,
                       Failure error, long durationMicros, String key) {
    }

    /** @param key the key of the Log step that wrote the entry */
    public record LogEntry(int sequence, int depth, String nodeId, String level, String message, String key) {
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
        } catch (SuspendSignal s) {
            return run.trace(Status.SUSPENDED, null, null, null);
        }
    }

    /**
     * Checks a run's inputs and parameters without running any activity: required inputs, types,
     * constraints and configuration values. Executions use it while VALIDATING so bad input fails
     * before the execution is queued.
     */
    public Optional<Failure> checkInputs(WorkflowDefinition definition, Map<String, Object> inputs,
                                         WorkflowEnvironment environment, UUID environmentId) {
        Run run = new Run(environment, new Options(environmentId, Set.of(), 0, null));
        try {
            run.initialize(run.frame(definition, 0, "main"), inputs == null ? Map.of() : inputs);
            return Optional.empty();
        } catch (Fault f) {
            return Optional.of(f.failure);
        } catch (Stop s) {
            return Optional.of(s.failure);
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

    /** A path reached an unresolved durable wait (executions only). Not catchable by Try / catch. */
    private static final class SuspendSignal extends RuntimeException {
        /** Key of the step that waits itself; null when a container suspends because of its children. */
        final String originKey;
        final String detail;

        SuspendSignal(String originKey, String detail) {
            super(null, null, false, false);
            this.originKey = originKey;
            this.detail = detail;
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
        /** "main", or the caller's path plus the calling step and attempt for sub-workflows. */
        final String path;
        final Map<String, Object> globals = new LinkedHashMap<>();
        final Map<String, Compiled> compiled = new HashMap<>();

        Frame(WorkflowDefinition definition, WorkflowGraph graph, int depth, String name, String path) {
            this.definition = definition;
            this.graph = graph;
            this.depth = depth;
            this.name = name;
            this.path = path;
        }
    }

    /**
     * Variables introduced by enclosing containers, a human-readable description of where we are,
     * and the machine path of enclosing iterations and branches (part of every step key).
     */
    private record Locals(Map<String, Object> values, String context, String path) {
        static final Locals NONE = new Locals(Map.of(), "", "");

        Locals with(String name, Object value, String label, String segment) {
            Map<String, Object> v = new LinkedHashMap<>(values);
            if (name != null) {
                v.put(name, value);
            }
            return new Locals(v, context.isEmpty() ? label : context + " › " + label,
                    path.isEmpty() ? segment : path + "/" + segment);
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
            this.host = options.host();
        }

        final ExecutionHost host;

        Frame frame(WorkflowDefinition definition, int depth, String name) {
            return frame(definition, depth, name, "main");
        }

        Frame frame(WorkflowDefinition definition, int depth, String name, String path) {
            WorkflowValidator.Result result = validator.validate(definition, environment);
            if (!result.valid()) {
                throw new Stop("InvalidDefinition", (depth == 0 ? "The workflow" : name) + " has validation errors: "
                        + result.errors().getFirst().message(), result.errors().getFirst().nodeId());
            }
            return new Frame(definition, result.graph(), depth, name, path);
        }

        String key(Frame frame, Locals locals, Node node) {
            return frame.path + "|" + locals.path() + "|" + node.id();
        }

        /** Asks the host for a timer or approval; suspends the current path while it is pending. */
        Map<String, Object> awaitOrSuspend(ExecutionHost.WaitRequest request, String waitingDetail) {
            return host.await(request).orElseThrow(() -> new SuspendSignal(request.key(), waitingDetail));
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
            } catch (SuspendSignal suspend) {
                String stepKey = key(frame, locals, node);
                boolean waitsItself = suspend.originKey != null
                        && (suspend.originKey.equals(stepKey) || suspend.originKey.startsWith(stepKey + "#")
                            || suspend.originKey.startsWith(stepKey + "@"));
                record(frame, node, locals, waitsItself ? StepStatus.WAITING : StepStatus.RUNNING, null,
                        waitsItself ? suspend.detail : "Waiting for activities inside it", null, started, index);
                throw suspend;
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
                    logs.add(new LogEntry(stepIndex + 1, frame.depth, node.id(), level, message, key(frame, locals, node)));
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
                        runRegion(frame, node, "body", locals.with(itemVariable, typed, label + " #" + i,
                                node.id() + "#" + i));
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
                        runRegion(frame, node, "body", locals.with(null, null, label + " #" + iterations,
                                node.id() + "#" + iterations));
                    }
                    return new Outcome(StepStatus.COMPLETED, "done", iterations + " iteration(s)");
                }
                case ActivityCatalog.PARALLEL -> {
                    long branches = Config.integer(node, "branches").orElse(2L);
                    int waiting = 0;
                    for (int b = 1; b <= branches; b++) {
                        try {
                            runRegion(frame, node, "branch-" + b, locals.with(null, null, label + " branch " + b,
                                    node.id() + ".b" + b));
                        } catch (SuspendSignal s) {
                            // Keep going: the other branches' waits overlap with this one.
                            waiting++;
                        }
                    }
                    if (waiting > 0) {
                        throw new SuspendSignal(null, waiting + " of " + branches + " branch(es) waiting");
                    }
                    return Outcome.next(branches + " branch(es) completed"
                            + (host == null ? " (run one after another in debug runs)" : ""));
                }
                case ActivityCatalog.TRY_CATCH -> {
                    try {
                        runRegion(frame, node, "try", locals.with(null, null, label + " try", node.id() + ".try"));
                        return Outcome.next("Try completed without error");
                    } catch (Fault f) {
                        Map<String, Object> error = new LinkedHashMap<>();
                        error.put("code", f.failure.code());
                        error.put("message", f.failure.message());
                        error.put("nodeId", f.failure.nodeId());
                        runRegion(frame, node, "catch", locals.with(Config.string(node, "errorVariable"), error,
                                label + " catch", node.id() + ".catch"));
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
                    if (host == null) {
                        return new Outcome(StepStatus.SKIPPED, "next",
                                "Would wait " + seconds + " s; debug runs do not wait");
                    }
                    if (seconds > 0) {
                        awaitOrSuspend(new ExecutionHost.WaitRequest(key(frame, locals, node), ExecutionHost.WaitKind.TIMER,
                                node.id(), label, seconds, Map.of()), "Waiting " + seconds + " s");
                    }
                    return Outcome.next("Waited " + seconds + " s");
                }
                case ActivityCatalog.INVOKE_WORKFLOW -> {
                    return invoke(frame, node, locals);
                }
                case ActivityCatalog.HUMAN_APPROVAL -> {
                    return approval(frame, node, locals);
                }
                case ActivityCatalog.BROWSER_ACTIONS -> {
                    return browser(frame, node, locals);
                }
                default -> {
                    ActivitySpec spec = catalog.find(node.type()).orElseThrow();
                    throw new Stop(host == null ? "NotAvailableInDebugRun" : "ActivityNotAvailable",
                            spec.label() + " cannot run yet: " + spec.runtimeNote(), node.id());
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
            Integer timeout = node.errorPolicy() == null ? null : node.errorPolicy().timeoutSeconds();
            int attempts = retry == null ? 1 : retry.maxAttempts();
            String name = sub.automationName() + " v" + version;
            String stepKey = key(frame, locals, node);
            Fault last = null;
            for (int attempt = 1; attempt <= attempts; attempt++) {
                if (host != null && attempt > 1 && retry.initialIntervalSeconds() > 0) {
                    long wait = Math.round(retry.initialIntervalSeconds() * Math.pow(retry.backoffCoefficient(), attempt - 2));
                    awaitOrSuspend(new ExecutionHost.WaitRequest(stepKey + "#retry" + attempt, ExecutionHost.WaitKind.TIMER,
                            node.id(), node.displayName(), wait, Map.of("attempt", attempt)),
                            "Waiting " + wait + " s before attempt " + attempt);
                }
                String deadlineKey = stepKey + "#deadline" + attempt;
                if (host != null && timeout != null && timeout > 0
                        && host.await(new ExecutionHost.WaitRequest(deadlineKey, ExecutionHost.WaitKind.DEADLINE, node.id(),
                        node.displayName(), timeout, Map.of("attempt", attempt))).isPresent()) {
                    last = new Fault("Timeout", name + " did not finish within " + timeout + " s.", node.id());
                    continue;
                }
                Frame child = frame(sub.definition(), frame.depth + 1, name, frame.path + ">" + locals.path() + "/"
                        + node.id() + "@" + attempt);
                try {
                    initializeChild(child, inputs, node);
                    Map<String, Object> outputs = execute(child);
                    if (host != null && timeout != null && timeout > 0) {
                        host.release(deadlineKey);
                    }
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
                    if (host != null && timeout != null && timeout > 0) {
                        host.release(deadlineKey);
                    }
                    last = f;
                }
            }
            throw new Fault("SubWorkflowFailed", name + " failed" + (attempts > 1 ? " after " + attempts + " attempts" : "")
                    + ": " + last.failure.message(), node.id());
        }

        /** Human approval: a durable wait for a decision by a member of the approver role. */
        Outcome approval(Frame frame, Node node, Locals locals) {
            if (host == null) {
                throw new Stop("NotAvailableInDebugRun", "Human approval waits for a person, so debug runs stop here."
                        + " Start an execution to wait for a real decision.", node.id());
            }
            String title = (String) coerce(DataType.STRING, evaluate(frame, node, Config.string(node, "title"), locals),
                    "Title", node.id(), false);
            Integer timeout = node.errorPolicy() == null ? null : node.errorPolicy().timeoutSeconds();
            Map<String, Object> details = new LinkedHashMap<>();
            details.put("title", title);
            details.put("instructions", Config.string(node, "instructions"));
            details.put("assigneeRoleId", Config.string(node, "assigneeRoleId"));
            Map<String, Object> resolution = awaitOrSuspend(new ExecutionHost.WaitRequest(key(frame, locals, node),
                    ExecutionHost.WaitKind.APPROVAL, node.id(), node.displayName(), timeout == null ? 0 : timeout, details),
                    "Waiting for approval: " + title);
            String decision = String.valueOf(resolution.get("decision"));
            if ("TIMED_OUT".equals(decision)) {
                throw new Fault("ApprovalTimedOut", "No decision on '" + title + "' within " + timeout + " s.", node.id());
            }
            Object comment = resolution.get("comment") == null ? "" : resolution.get("comment");
            String commentVariable = Config.string(node, "commentVariable");
            if (!commentVariable.isBlank()) {
                frame.globals.put(commentVariable, coerce(DataType.STRING, comment, "Comment", node.id(), false));
            }
            boolean approved = "APPROVED".equals(decision);
            return new Outcome(StepStatus.COMPLETED, approved ? "approved" : "rejected",
                    (approved ? "Approved" : "Rejected") + " by " + resolution.get("decidedBy")
                            + (String.valueOf(comment).isBlank() ? "" : ": " + comment));
        }

        /**
         * Browser actions: a durable wait for a worker (ADR-0007). Every expression is evaluated here,
         * so the worker receives concrete values and replays reproduce the same task. A FAILED result
         * is a normal, catchable workflow error and may be retried; an UNKNOWN result stops the
         * execution, because the target system may have changed.
         */
        Outcome browser(Frame frame, Node node, Locals locals) {
            if (host == null) {
                throw new Stop("NotAvailableInDebugRun", "Browser actions run on a registered worker, so debug runs stop"
                        + " here. Start an execution to run them.", node.id());
            }
            String startUrl = (String) coerce(DataType.STRING, evaluate(frame, node, Config.string(node, "startUrl"),
                    locals), "Start URL", node.id(), false);
            if (!startUrl.matches("^https?://\\S+$")) {
                throw new Fault("InvalidUrl", "The start URL must be an http or https URL: " + startUrl, node.id());
            }
            List<Map<String, Object>> steps = new ArrayList<>();
            for (Map<String, Object> s : Config.list(node, "steps")) {
                Map<String, Object> step = new LinkedHashMap<>();
                step.put("action", String.valueOf(s.get("action")));
                if (s.get("selector") instanceof String selector && !selector.isBlank()) {
                    step.put("selector", selector);
                }
                if (s.get("value") instanceof String expr && !expr.isBlank()) {
                    step.put("value", coerce(DataType.STRING, evaluate(frame, node, expr, locals), "Step value",
                            node.id(), false));
                }
                if (s.get("name") instanceof String name && !name.isBlank()) {
                    step.put("name", name);
                }
                steps.add(step);
            }
            String browser = Config.string(node, "browser").isBlank() ? "chrome" : Config.string(node, "browser");
            boolean headless = !"visible".equals(Config.string(node, "display"));
            Map<String, Object> task = new LinkedHashMap<>();
            task.put("type", "browser");
            task.put("startUrl", startUrl);
            task.put("browser", browser);
            task.put("headless", headless);
            task.put("steps", steps);
            Map<String, Object> details = new LinkedHashMap<>();
            details.put("capability", "browser");
            String pool = Config.string(node, "pool");
            if (!pool.isBlank()) {
                details.put("pool", pool.strip());
            }
            details.put("interactive", !headless);
            details.put("task", task);

            RetryPolicy retry = node.errorPolicy() == null ? null : node.errorPolicy().retry();
            Integer timeout = node.errorPolicy() == null ? null : node.errorPolicy().timeoutSeconds();
            int attempts = retry == null ? 1 : retry.maxAttempts();
            String stepKey = key(frame, locals, node);
            Fault last = null;
            for (int attempt = 1; attempt <= attempts; attempt++) {
                if (attempt > 1 && retry.initialIntervalSeconds() > 0) {
                    long wait = Math.round(retry.initialIntervalSeconds() * Math.pow(retry.backoffCoefficient(), attempt - 2));
                    awaitOrSuspend(new ExecutionHost.WaitRequest(stepKey + "#retry" + attempt, ExecutionHost.WaitKind.TIMER,
                            node.id(), node.displayName(), wait, Map.of("attempt", attempt)),
                            "Waiting " + wait + " s before attempt " + attempt);
                }
                String deadlineKey = stepKey + "#deadline" + attempt;
                if (timeout != null && timeout > 0
                        && host.await(new ExecutionHost.WaitRequest(deadlineKey, ExecutionHost.WaitKind.DEADLINE, node.id(),
                        node.displayName(), timeout, Map.of("attempt", attempt))).isPresent()) {
                    last = new Fault("Timeout", node.displayName() + " did not finish within " + timeout + " s.", node.id());
                    continue;
                }
                Map<String, Object> request = new LinkedHashMap<>(details);
                request.put("attempt", attempt);
                Map<String, Object> result = awaitOrSuspend(new ExecutionHost.WaitRequest(stepKey + "@" + attempt,
                        ExecutionHost.WaitKind.WORKER, node.id(), node.displayName(), 0, request),
                        "Waiting for a worker (" + steps.size() + " browser steps)");
                if (timeout != null && timeout > 0) {
                    host.release(deadlineKey);
                }
                String status = String.valueOf(result.get("status"));
                String worker = String.valueOf(result.getOrDefault("workerName", "a worker"));
                Map<String, Object> error = result.get("error") instanceof Map<?, ?> m ? stringMap(m) : Map.of();
                String message = String.valueOf(error.getOrDefault("message", "No details were reported."));
                if ("UNKNOWN".equals(status)) {
                    throw new Stop("OutcomeUnknown", "The outcome of '" + node.displayName() + "' on " + worker
                            + " is unknown: " + message + " Check the target system before running it again.", node.id());
                }
                if (!"SUCCEEDED".equals(status)) {
                    String code = String.valueOf(error.getOrDefault("code", "BrowserActionFailed"));
                    last = new Fault(code.matches("^[A-Za-z][A-Za-z0-9]{0,63}$") ? code : "BrowserActionFailed",
                            node.displayName() + " failed on " + worker + ": " + message, node.id());
                    continue;
                }
                Map<String, Object> outputs = result.get("outputs") instanceof Map<?, ?> m ? stringMap(m) : Map.of();
                String resultVariable = Config.string(node, "resultVariable");
                if (!resultVariable.isBlank()) {
                    frame.globals.put(resultVariable, coerce(DataType.OBJECT, outputs, "Browser result", node.id(), false));
                }
                Object evidence = result.get("evidenceCount");
                String retried = attempt > 1 ? " after " + attempt + " attempts" : "";
                return Outcome.next("Ran " + steps.size() + " browser steps on " + worker + retried
                        + (evidence == null ? "" : "; " + evidence + " evidence files"));
            }
            throw last;
        }

        static Map<String, Object> stringMap(Map<?, ?> map) {
            Map<String, Object> copy = new LinkedHashMap<>();
            map.forEach((k, v) -> copy.put(String.valueOf(k), v));
            return copy;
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
                throw new Stop("StepLimitExceeded", (host == null ? "Debug runs" : "Executions") + " stop after "
                        + options.limits().maxSteps() + " steps.", node.id());
            }
            if ((System.nanoTime() - startedNanos) / 1_000_000 > options.limits().maxMillis()) {
                throw new Stop("TimeLimitExceeded", (host == null ? "Debug runs stop after " : "An execution may compute for at most ")
                        + options.limits().maxMillis() / 1000 + " seconds" + (host == null ? "." : " per advance."), node.id());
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
                    locals.context(), port, detail, variables, error, micros, key(frame, locals, node));
            // Containers finish after their bodies; keep the step at the position where the activity began.
            steps.add(Math.min(index, steps.size()), step);
        }

        Trace trace(Status status, Map<String, Object> outputs, Failure error, Pause pause) {
            List<Step> numbered = new ArrayList<>(steps.size());
            for (int i = 0; i < steps.size(); i++) {
                Step s = steps.get(i);
                numbered.add(new Step(i + 1, s.depth(), s.workflow(), s.nodeId(), s.nodeType(), s.label(), s.status(),
                        s.context(), s.port(), s.detail(), s.variables(), s.error(), s.durationMicros(), s.key()));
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
