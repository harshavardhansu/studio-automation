package com.studioautomation.platform.workflow;

import java.util.LinkedHashMap;
import java.util.Map;
import java.util.TreeMap;
import java.util.concurrent.ConcurrentHashMap;

import dev.cel.bundle.Cel;
import dev.cel.bundle.CelBuilder;
import dev.cel.bundle.CelFactory;
import dev.cel.common.CelAbstractSyntaxTree;
import dev.cel.common.CelOptions;
import dev.cel.common.CelValidationException;
import dev.cel.common.types.CelType;
import dev.cel.parser.CelStandardMacro;
import dev.cel.runtime.CelEvaluationException;
import dev.cel.runtime.CelRuntime;

/**
 * Compiles and evaluates workflow expressions written in CEL (Common Expression Language).
 * CEL is side-effect free and cannot loop forever; list macros are capped by
 * {@link #MAX_COMPREHENSION_ITERATIONS}. Thread-safe.
 */
public final class ExpressionEngine {

    public static final int MAX_EXPRESSION_LENGTH = 4000;
    public static final int MAX_COMPREHENSION_ITERATIONS = 10_000;

    private static final CelOptions OPTIONS = CelOptions.current()
            .maxExpressionCodePointSize(MAX_EXPRESSION_LENGTH)
            .comprehensionMaxIterations(MAX_COMPREHENSION_ITERATIONS)
            .enableHeterogeneousNumericComparisons(true)
            .build();

    private final Map<String, Cel> environments = new ConcurrentHashMap<>();

    /** A compiled expression and its static result type. */
    public record Compiled(String source, CelType resultType, CelRuntime.Program program) {
    }

    /** A compile or evaluation failure with a user-facing message. */
    public static final class ExpressionException extends Exception {
        public ExpressionException(String message) {
            super(message);
        }
    }

    /**
     * Type-checks an expression against the variables in scope.
     *
     * @param scope variable name to type; parameters use dotted names such as {@code params.limit}
     */
    public Compiled compile(String expression, Map<String, DataType> scope) throws ExpressionException {
        if (expression == null || expression.isBlank()) {
            throw new ExpressionException("Expression is empty.");
        }
        Cel cel = environment(scope);
        try {
            CelAbstractSyntaxTree ast = cel.compile(expression).getAst();
            return new Compiled(expression, ast.getResultType(), cel.createProgram(ast));
        } catch (CelValidationException e) {
            throw new ExpressionException(describe(e));
        } catch (Exception e) {
            throw new ExpressionException("Expression could not be compiled: " + e.getMessage());
        }
    }

    /** Evaluates with plain variable values; returns a plain value. */
    public Object evaluate(Compiled compiled, Map<String, Object> variables) throws ExpressionException {
        Map<String, Object> input = new LinkedHashMap<>();
        variables.forEach((k, v) -> input.put(k, Values.toCel(v)));
        try {
            return Values.fromCel(compiled.program().eval(input));
        } catch (CelEvaluationException e) {
            String message = e.getMessage() == null ? "evaluation failed" : e.getMessage();
            message = message.replaceFirst("^evaluation error at <input>:\\d+: ", "");
            throw new ExpressionException("Expression '" + abbreviate(compiled.source()) + "' failed: " + message);
        }
    }

    private Cel environment(Map<String, DataType> scope) {
        Map<String, DataType> sorted = new TreeMap<>(scope);
        String key = sorted.toString();
        if (environments.size() > 1000) {
            environments.clear();
        }
        return environments.computeIfAbsent(key, k -> {
            CelBuilder builder = CelFactory.standardCelBuilder()
                    .setOptions(OPTIONS)
                    .setStandardMacros(CelStandardMacro.STANDARD_MACROS);
            sorted.forEach((name, type) -> builder.addVar(name, type.celType()));
            return builder.build();
        });
    }

    private static String describe(CelValidationException e) {
        StringBuilder message = new StringBuilder();
        e.getErrors().forEach(issue -> {
            if (!message.isEmpty()) {
                message.append("; ");
            }
            String text = issue.getMessage().replace(" (in container '')", "");
            int column = issue.getSourceLocation().getColumn();
            message.append(text);
            if (column >= 0) {
                message.append(" (at character ").append(column + 1).append(')');
            }
        });
        return message.isEmpty() ? "Invalid expression." : message.toString();
    }

    static String abbreviate(String s) {
        return s.length() <= 80 ? s : s.substring(0, 77) + "...";
    }
}
