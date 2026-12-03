package com.studioautomation.platform.workflow;

import static com.studioautomation.platform.workflow.Wf.list;
import static com.studioautomation.platform.workflow.Wf.map;
import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.util.List;
import java.util.Optional;
import java.util.UUID;

import org.junit.jupiter.api.Test;

import com.studioautomation.platform.workflow.WorkflowCodec.InvalidDefinitionException;

class WorkflowValidatorTests {

    final ActivityCatalog catalog = new ActivityCatalog();
    final WorkflowValidator validator = new WorkflowValidator(catalog, new ExpressionEngine());
    final WorkflowCodec codec = new WorkflowCodec();

    List<ValidationIssue> errors(Wf wf) {
        return validator.validate(wf.build(), WorkflowEnvironment.EMPTY).errors();
    }

    List<String> codes(Wf wf) {
        return errors(wf).stream().map(ValidationIssue::code).toList();
    }

    @Test
    void starterWorkflowIsValidAndCanonicalFormIsStable() {
        WorkflowDefinition starter = WorkflowDefinition.starter();
        assertThat(validator.validate(starter, WorkflowEnvironment.EMPTY).valid()).isTrue();
        String canonical = codec.canonical(starter);
        WorkflowDefinition reread = codec.read(codec.pretty(starter));
        assertThat(codec.canonical(reread)).isEqualTo(canonical);
        assertThat(codec.hash(reread)).isEqualTo(codec.hash(starter)).hasSize(64);
    }

    @Test
    void canonicalFormIgnoresOrderOfNodesConnectionsAndKeys() {
        Wf a = Wf.create().var("x", "INTEGER", "1")
                .node("start", "start").node("set", "assign", "assignments", list(map("variable", "x", "value", "2")))
                .node("end", "end").link("start", "next", "set").link("set", "next", "end");
        Wf b = Wf.create().var("x", "INTEGER", "1")
                .node("end", "end").node("set", "assign", "assignments", list(map("value", "2", "variable", "x")))
                .node("start", "start").link("set", "next", "end").link("start", "next", "set");
        assertThat(codec.hash(a.build())).isEqualTo(codec.hash(b.build()));
    }

    @Test
    void codecRejectsUnknownFieldsAndUnsupportedSchemaVersions() {
        assertThatThrownBy(() -> codec.read("{\"schemaVersion\":\"1.0\",\"nodez\":[]}"))
                .isInstanceOf(InvalidDefinitionException.class).hasMessageContaining("nodez");
        assertThatThrownBy(() -> codec.read("{\"schemaVersion\":\"9.0\"}"))
                .isInstanceOf(InvalidDefinitionException.class).hasMessageContaining("Unsupported schemaVersion");
        assertThatThrownBy(() -> codec.read("not json")).isInstanceOf(InvalidDefinitionException.class);
    }

    @Test
    void expressionsAreTypeCheckedAgainstDeclaredVariables() {
        Wf wf = Wf.create().var("total", "NUMBER", "0.0")
                .node("start", "start")
                .node("check", "if", "condition", "totl > 10")
                .node("log", "log", "level", "INFO", "message", "total")
                .node("end", "end")
                .link("start", "next", "check").link("check", "true", "log").link("check", "false", "end")
                .link("log", "next", "end");
        List<ValidationIssue> errors = errors(wf);
        assertThat(errors).extracting(ValidationIssue::code).containsExactlyInAnyOrder("invalid-expression", "type-mismatch");
        assertThat(errors).filteredOn(i -> i.code().equals("invalid-expression"))
                .first().satisfies(i -> {
                    assertThat(i.nodeId()).isEqualTo("check");
                    assertThat(i.message()).contains("undeclared reference to 'totl'");
                });
        assertThat(errors).filteredOn(i -> i.code().equals("type-mismatch")).first()
                .satisfies(i -> assertThat(i.message()).contains("must produce a string but produces double"));
    }

    @Test
    void structureRulesAreEnforced() {
        Wf cycle = Wf.create().node("start", "start").node("a", "log", "message", "'a'").node("b", "log", "message", "'b'")
                .link("start", "next", "a").link("a", "next", "b").link("b", "next", "a");
        assertThat(codes(cycle)).contains("cycle");

        Wf unreachable = Wf.create().node("start", "start").node("end", "end").node("lost", "log", "message", "'x'")
                .link("start", "next", "end");
        assertThat(codes(unreachable)).containsExactly("unreachable");

        Wf openBranch = Wf.create().node("start", "start").node("check", "if", "condition", "true").node("end", "end")
                .link("start", "next", "check").link("check", "true", "end");
        assertThat(errors(openBranch)).extracting(ValidationIssue::message)
                .anyMatch(m -> m.contains("Output 'False' of 'check' is not connected"));

        Wf noStart = Wf.create().node("end", "end");
        assertThat(codes(noStart)).contains("missing-start");
    }

    @Test
    void connectionsCannotLeaveALoopBody() {
        Wf wf = Wf.create().in("items", "LIST", true)
                .node("start", "start")
                .node("loop", "forEach", "items", "items", "itemVariable", "item")
                .node("inside", "log", "message", "string(item)")
                .node("end", "end")
                .link("start", "next", "loop").link("loop", "body", "inside").link("inside", "next", "end")
                .link("loop", "done", "end");
        assertThat(codes(wf)).contains("crosses-scope");
    }

    @Test
    void loopItemIsOnlyVisibleInsideTheBody() {
        Wf wf = Wf.create().in("items", "LIST", true)
                .node("start", "start")
                .node("loop", "forEach", "items", "items", "itemVariable", "item")
                .node("inside", "log", "message", "string(item)")
                .node("after", "log", "message", "string(item)")
                .node("end", "end")
                .link("start", "next", "loop").link("loop", "body", "inside").link("loop", "done", "after")
                .link("after", "next", "end");
        List<ValidationIssue> errors = errors(wf);
        assertThat(errors).hasSize(1);
        assertThat(errors.getFirst().nodeId()).isEqualTo("after");
    }

    @Test
    void argumentsAreReadOnlyAndOutputsMustBeSet() {
        Wf wf = Wf.create().in("invoiceId", "STRING", true).out("status", "STRING")
                .node("start", "start")
                .node("set", "assign", "assignments", list(map("variable", "invoiceId", "value", "'x'")))
                .node("end", "end")
                .link("start", "next", "set").link("set", "next", "end");
        List<ValidationIssue> errors = errors(wf);
        assertThat(errors).extracting(ValidationIssue::code).containsExactlyInAnyOrder("unknown-variable", "missing-output");
        assertThat(errors).filteredOn(i -> i.code().equals("unknown-variable")).first()
                .satisfies(i -> assertThat(i.message()).contains("read-only"));
    }

    @Test
    void parallelBranchesMayNotSetTheSameVariable() {
        Wf wf = Wf.create().var("x", "INTEGER", "")
                .node("start", "start")
                .node("par", "parallel", "branches", 2)
                .node("a", "assign", "assignments", list(map("variable", "x", "value", "1")))
                .node("b", "assign", "assignments", list(map("variable", "x", "value", "2")))
                .node("end", "end")
                .link("start", "next", "par").link("par", "branch-1", "a").link("par", "branch-2", "b")
                .link("par", "next", "end");
        assertThat(codes(wf)).containsExactly("parallel-write-conflict");
    }

    @Test
    void switchCasesMustBeComparableWithTheValue() {
        Wf wf = Wf.create().in("tier", "STRING", true)
                .node("start", "start")
                .node("sw", "switch", "value", "tier", "cases", list(map("port", "gold", "match", "'gold'"),
                        map("port", "silver", "match", "2")))
                .node("end", "end")
                .link("start", "next", "sw").link("sw", "gold", "end").link("sw", "silver", "end").link("sw", "default", "end");
        List<ValidationIssue> errors = errors(wf);
        assertThat(errors).hasSize(1);
        assertThat(errors.getFirst().message()).contains("case 'silver'");
    }

    @Test
    void unsupportedErrorPolicyAndUnknownSettingsAreRejected() {
        Wf wf = Wf.create()
                .node("start", "start")
                .nodeWithPolicy("log", "log", map("retry", map("maxAttempts", 3, "initialIntervalSeconds", 1,
                        "backoffCoefficient", 2.0)), "message", "'x'", "colour", "red")
                .node("end", "end")
                .link("start", "next", "log").link("log", "next", "end");
        assertThat(codes(wf)).containsExactlyInAnyOrder("retry-not-supported", "unknown-field");
    }

    @Test
    void subWorkflowContractIsChecked() {
        UUID child = UUID.randomUUID();
        WorkflowDefinition callee = Wf.create().in("amount", "NUMBER", true).out("approved", "BOOLEAN")
                .node("start", "start").node("end", "end", "outputs", map("approved", "amount < 100.0"))
                .link("start", "next", "end").build();
        WorkflowEnvironment env = new StubEnvironment().withSubWorkflow(child, 1, "Check", callee);
        Wf caller = Wf.create().var("ok", "STRING", "")
                .node("start", "start")
                .node("call", "invokeWorkflow", "automationId", child.toString(), "version", 1,
                        "inputs", map("amout", "5.0"), "outputs", map("ok", "approved"))
                .node("end", "end")
                .link("start", "next", "call").link("call", "next", "end");
        List<String> codes = validator.validate(caller.build(), env).errors().stream().map(ValidationIssue::code).toList();
        assertThat(codes).containsExactlyInAnyOrder("unknown-input", "missing-input", "type-mismatch");

        Wf missing = Wf.create()
                .node("start", "start")
                .node("call", "invokeWorkflow", "automationId", child.toString(), "version", 2)
                .node("end", "end")
                .link("start", "next", "call").link("call", "next", "end");
        assertThat(validator.validate(missing.build(), env).errors()).extracting(ValidationIssue::code)
                .containsExactly("unknown-subworkflow");
    }

    @Test
    void parametersWarnWhenTheConfigurationKeyIsMissing() {
        Wf wf = Wf.create().param("limit", "NUMBER", "invoice.limit")
                .node("start", "start").node("log", "log", "message", "string(params.limit)").node("end", "end")
                .link("start", "next", "log").link("log", "next", "end");
        var result = validator.validate(wf.build(), WorkflowEnvironment.EMPTY);
        assertThat(result.valid()).isTrue();
        assertThat(result.issues()).extracting(ValidationIssue::code).containsExactly("unknown-config-key");
        assertThat(validator.validate(wf.build(), new StubEnvironment().withConfig("invoice.limit", 10.0)).issues()).isEmpty();
    }

    /** Minimal in-memory environment. */
    static final class StubEnvironment implements WorkflowEnvironment {
        final java.util.Map<String, SubWorkflow> subs = new java.util.HashMap<>();
        final java.util.Map<String, Object> config = new java.util.HashMap<>();

        StubEnvironment withSubWorkflow(UUID id, int version, String name, WorkflowDefinition definition) {
            subs.put(id + "@" + version, new SubWorkflow(id, name, version, definition));
            return this;
        }

        StubEnvironment withConfig(String key, Object value) {
            config.put(key, value);
            return this;
        }

        @Override
        public Optional<SubWorkflow> subWorkflow(UUID automationId, int versionNumber) {
            return Optional.ofNullable(subs.get(automationId + "@" + versionNumber));
        }

        @Override
        public boolean configurationKeyExists(String key) {
            return config.containsKey(key);
        }

        @Override
        public Optional<Object> configurationValue(String key, UUID environmentId) {
            return Optional.ofNullable(config.get(key));
        }

        @Override
        public boolean roleExists(UUID roleId) {
            return false;
        }
    }
}
