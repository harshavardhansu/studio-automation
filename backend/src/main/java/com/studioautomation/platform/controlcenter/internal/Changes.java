package com.studioautomation.platform.controlcenter.internal;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;

/** Builds the before/after map recorded in update audit events. */
final class Changes {

    private final Map<String, Object> changes = new LinkedHashMap<>();

    Changes field(String name, Object before, Object after) {
        if (!Objects.equals(before, after)) {
            Map<String, Object> change = new LinkedHashMap<>();
            change.put("from", before instanceof List<?> l ? List.copyOf(l) : before);
            change.put("to", after instanceof List<?> l ? List.copyOf(l) : after);
            changes.put(name, change);
        }
        return this;
    }

    boolean isEmpty() {
        return changes.isEmpty();
    }

    Map<String, Object> asDetails() {
        return Map.of("changes", changes);
    }
}
