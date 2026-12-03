package com.studioautomation.platform.workflow;

import java.util.List;
import java.util.Map;

import dev.cel.common.types.CelKind;
import dev.cel.common.types.CelType;
import dev.cel.common.types.ListType;
import dev.cel.common.types.MapType;
import dev.cel.common.types.SimpleType;

/** Data types of workflow arguments, variables and parameters, and their CEL equivalents. */
public enum DataType {
    STRING(SimpleType.STRING),
    INTEGER(SimpleType.INT),
    NUMBER(SimpleType.DOUBLE),
    BOOLEAN(SimpleType.BOOL),
    LIST(ListType.create(SimpleType.DYN)),
    OBJECT(MapType.create(SimpleType.STRING, SimpleType.DYN)),
    ANY(SimpleType.DYN);

    private final CelType celType;

    DataType(CelType celType) {
        this.celType = celType;
    }

    public CelType celType() {
        return celType;
    }

    /** Whether an expression whose static type is {@code type} can be stored in this type. DYN is checked at run time. */
    public boolean acceptsStatic(CelType type) {
        CelKind kind = type.kind();
        if (this == ANY || kind == CelKind.DYN) {
            return true;
        }
        return switch (this) {
            case STRING -> kind == CelKind.STRING;
            case INTEGER -> kind == CelKind.INT;
            case NUMBER -> kind == CelKind.DOUBLE || kind == CelKind.INT;
            case BOOLEAN -> kind == CelKind.BOOL;
            case LIST -> kind == CelKind.LIST;
            case OBJECT -> kind == CelKind.MAP;
            case ANY -> true;
        };
    }

    /** The value a variable of this type holds before anything is assigned to it. */
    public Object defaultValue() {
        return switch (this) {
            case STRING -> "";
            case INTEGER -> 0L;
            case NUMBER -> 0.0;
            case BOOLEAN -> false;
            case LIST -> List.of();
            case OBJECT -> Map.of();
            case ANY -> null;
        };
    }

    /**
     * Converts a plain value (see {@link Values}) to this type, widening integers to numbers.
     *
     * @throws IllegalArgumentException with a user-facing message when the value does not fit
     */
    public Object coerce(Object value) {
        if (this == ANY) {
            return value;
        }
        if (value == null) {
            throw new IllegalArgumentException("expected " + describe() + " but got null");
        }
        Object result = switch (this) {
            case STRING -> value instanceof String ? value : null;
            case INTEGER -> value instanceof Long ? value : null;
            case NUMBER -> value instanceof Double ? value : value instanceof Long l ? (Object) l.doubleValue() : null;
            case BOOLEAN -> value instanceof Boolean ? value : null;
            case LIST -> value instanceof List<?> ? value : null;
            case OBJECT -> value instanceof Map<?, ?> ? value : null;
            case ANY -> value;
        };
        if (result == null) {
            throw new IllegalArgumentException("expected " + describe() + " but got " + Values.describeType(value));
        }
        return result;
    }

    public String describe() {
        return switch (this) {
            case STRING -> "a string";
            case INTEGER -> "an integer";
            case NUMBER -> "a number";
            case BOOLEAN -> "a boolean";
            case LIST -> "a list";
            case OBJECT -> "an object";
            case ANY -> "any value";
        };
    }
}
