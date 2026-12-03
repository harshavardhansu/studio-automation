package com.studioautomation.platform.workflow;

import static org.assertj.core.api.Assertions.assertThat;

import org.junit.jupiter.api.Test;

import com.studioautomation.platform.workflow.DefinitionDiff.Change;
import com.studioautomation.platform.workflow.DefinitionDiff.Kind;

class DefinitionDiffTests {

    final DefinitionDiff diff = new DefinitionDiff(new WorkflowCodec());

    Wf base() {
        return Wf.create().in("name", "STRING", true)
                .node("start", "start")
                .node("hello", "log", "message", "'Hello ' + name")
                .node("end", "end")
                .link("start", "next", "hello").link("hello", "next", "end");
    }

    @Test
    void identicalDefinitionsHaveNoChanges() {
        var result = diff.compare(base().build(), base().build());
        assertThat(result.identical()).isTrue();
        assertThat(result.fromHash()).isEqualTo(result.toHash());
    }

    @Test
    void reportsNodeArgumentAndConnectionChanges() {
        var to = Wf.create().in("name", "STRING", false)
                .node("start", "start")
                .node("hello", "log", "level", "WARN", "message", "'Hi ' + name")
                .node("bye", "log", "message", "'Bye'")
                .node("end", "end")
                .link("start", "next", "hello").link("hello", "next", "bye").link("bye", "next", "end");
        var result = diff.compare(base().build(), to.build());

        assertThat(result.changes()).extracting(Change::kind, Change::area, Change::key).containsExactly(
                org.assertj.core.groups.Tuple.tuple(Kind.CHANGED, "ARGUMENT", "name"),
                org.assertj.core.groups.Tuple.tuple(Kind.CHANGED, "NODE", "hello"),
                org.assertj.core.groups.Tuple.tuple(Kind.ADDED, "NODE", "bye"),
                org.assertj.core.groups.Tuple.tuple(Kind.REMOVED, "CONNECTION", "hello:next → end"),
                org.assertj.core.groups.Tuple.tuple(Kind.ADDED, "CONNECTION", "bye:next → end"),
                org.assertj.core.groups.Tuple.tuple(Kind.ADDED, "CONNECTION", "hello:next → bye"));
        Change hello = result.changes().get(1);
        assertThat(hello.fields()).extracting(DefinitionDiff.FieldChange::field)
                .containsExactly("config.level", "config.message");
        assertThat(result.fromHash()).isNotEqualTo(result.toHash());
    }
}
