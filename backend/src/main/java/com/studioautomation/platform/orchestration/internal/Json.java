package com.studioautomation.platform.orchestration.internal;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import org.springframework.stereotype.Component;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.json.JsonMapper;

import com.studioautomation.platform.workflow.Values;

/** JSON conversion for jsonb columns. Values read back always go through {@link Values#fromJson}. */
@Component
class Json {

    /** Step variables larger than this are stored as a size marker instead of their values. */
    static final int MAX_STEP_VARIABLES_BYTES = 32_768;

    private final JsonMapper mapper;

    Json(JsonMapper mapper) {
        this.mapper = mapper;
    }

    String write(Object value) {
        return mapper.writeValueAsString(value);
    }

    JsonNode tree(Object value) {
        return value instanceof String s ? mapper.readTree(s) : mapper.valueToTree(value);
    }

    JsonNode read(String text) {
        return text == null ? null : mapper.readTree(text);
    }

    @SuppressWarnings("unchecked")
    Map<String, Object> map(String text) {
        if (text == null) {
            return null;
        }
        Object value = Values.fromJson(mapper.readTree(text));
        return value instanceof Map<?, ?> m ? (Map<String, Object>) m : new LinkedHashMap<>();
    }

    /** Any JSON value as a plain Java value; null for SQL null. */
    Object value(String text) {
        return text == null ? null : Values.fromJson(mapper.readTree(text));
    }

    @SuppressWarnings("unchecked")
    List<Object> list(String text) {
        Object value = text == null ? null : Values.fromJson(mapper.readTree(text));
        return value instanceof List<?> l ? (List<Object>) l : List.of();
    }

    String stepVariables(Map<String, Object> variables) {
        String text = write(variables == null ? Map.of() : variables);
        return text.length() <= MAX_STEP_VARIABLES_BYTES ? text
                : write(Map.of("_truncated", true, "_bytes", text.length()));
    }
}
