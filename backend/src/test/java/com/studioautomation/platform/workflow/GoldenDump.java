package com.studioautomation.platform.workflow;

import java.nio.file.Files;
import java.nio.file.Path;
import java.util.*;
import org.junit.jupiter.api.Test;
import tools.jackson.databind.json.JsonMapper;

/** Records this engine's answers as reference data for the Python port (ADR-0009): backend-py/tests/data. */
class GoldenDump {
    @Test
    void dump() throws Exception {
        Path dir = Path.of(System.getenv().getOrDefault("GOLDEN_DIR", "../backend-py/tests/data"));
        JsonMapper json = JsonMapper.builder().build();
        Map<String, DataType> scope = new LinkedHashMap<>();
        Map<String, Object> vars = new LinkedHashMap<>();
        Map<String, Object> setup = (Map<String, Object>) json.readValue(Files.readString(dir.resolve("cel_scope.json")), Map.class);
        for (var e : setup.entrySet()) {
            Map<String, Object> v = (Map<String, Object>) e.getValue();
            scope.put(e.getKey(), DataType.valueOf((String) v.get("type")));
            vars.put(e.getKey(), Values.normalize(v.get("value")));
        }
        ExpressionEngine engine = new ExpressionEngine();
        List<Object> out = new ArrayList<>();
        for (String expr : Files.readAllLines(dir.resolve("cel_expressions.txt"))) {
            Map<String, Object> r = new LinkedHashMap<>();
            r.put("expr", expr);
            try {
                var c = engine.compile(expr, scope);
                r.put("type", c.resultType().name());
                r.put("kind", c.resultType().kind().name());
                try {
                    Object value = engine.evaluate(c, vars);
                    r.put("valueType", Values.describeType(value));
                    r.put("value", value instanceof Double d && (d.isNaN() || d.isInfinite()) ? d.toString() : value);
                } catch (Exception e) {
                    r.put("evalError", String.valueOf(e.getMessage()));
                }
            } catch (Exception e) {
                r.put("compileError", String.valueOf(e.getMessage()));
            }
            out.add(r);
        }
        Files.writeString(dir.resolve("cel_java_results.json"), json.writerWithDefaultPrettyPrinter().writeValueAsString(out));
        WorkflowCodec codec = new WorkflowCodec();
        List<Object> defs = new ArrayList<>();
        for (Object d : json.readValue(Files.readString(dir.resolve("definitions.json")), List.class)) {
            String text = json.writeValueAsString(d);
            Map<String, Object> r = new LinkedHashMap<>();
            r.put("input", d);
            try {
                var def = codec.read(text);
                r.put("canonical", codec.canonical(def));
                r.put("pretty", codec.pretty(def));
                r.put("hash", codec.hash(def));
                r.put("issues", new WorkflowValidator(new ActivityCatalog(), engine).validate(def, WorkflowEnvironment.EMPTY).issues());
            } catch (Exception e) {
                r.put("error", e.getMessage());
            }
            defs.add(r);
        }
        Files.writeString(dir.resolve("definitions_java_results.json"), json.writerWithDefaultPrettyPrinter().writeValueAsString(defs));
        Files.writeString(dir.resolve("catalog_java.json"), json.writerWithDefaultPrettyPrinter().writeValueAsString(new ActivityCatalog().all()));
    }

    /** Spring's next fire times, for the Python schedules. */
    @Test
    void cron() throws Exception {
        Path dir = Path.of(System.getenv().getOrDefault("GOLDEN_DIR", "../backend-py/tests/data"));
        JsonMapper json = JsonMapper.builder().build();
        Map<String, List<String>> cases = (Map<String, List<String>>) json.readValue(Files.readString(dir.resolve("cron_cases.json")), Map.class);
        Map<String, Object> out = new LinkedHashMap<>();
        for (String text : cases.get("expressions")) {
            String cron = text.strip().split("\\s+").length == 5 ? "0 " + text.strip() : text.strip();
            org.springframework.scheduling.support.CronExpression expression;
            try {
                expression = org.springframework.scheduling.support.CronExpression.parse(cron);
            } catch (IllegalArgumentException e) {
                out.put(text, null);
                continue;
            }
            Map<String, Object> byZone = new LinkedHashMap<>();
            for (String zone : cases.get("zones")) {
                List<Object> runs = new ArrayList<>();
                for (String start : cases.get("starts")) {
                    List<String> times = new ArrayList<>();
                    var at = java.time.Instant.parse(start).atZone(java.time.ZoneId.of(zone));
                    for (int i = 0; i < 5; i++) {
                        at = expression.next(at);
                        if (at == null) {
                            break;
                        }
                        times.add(at.toInstant().toString());
                    }
                    runs.add(times);
                }
                byZone.put(zone, runs);
            }
            out.put(text, byZone);
        }
        Files.writeString(dir.resolve("cron_java_results.json"), json.writeValueAsString(out));
    }
}
