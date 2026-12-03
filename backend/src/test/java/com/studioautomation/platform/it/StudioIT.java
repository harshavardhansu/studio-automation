package com.studioautomation.platform.it;

import static com.studioautomation.platform.workflow.Wf.list;
import static com.studioautomation.platform.workflow.Wf.map;
import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;

import java.sql.Connection;
import java.sql.SQLException;
import java.sql.Statement;
import java.util.List;
import java.util.Map;
import java.util.UUID;

import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.test.web.servlet.MvcResult;
import tools.jackson.databind.JsonNode;

import com.studioautomation.platform.workflow.Wf;
import com.studioautomation.platform.workflow.WorkflowCodec;

/** The Studio API end to end: drafts, validation, debug runs, publishing, comparison and export. */
class StudioIT extends IntegrationTestSupport {

    @Autowired
    WorkflowCodec codec;

    record Fixture(UUID tenant, String admin, String workspace, String project) {
        String path(String automationId, String suffix) {
            return tenantPath(tenant, "/automations/" + automationId + suffix);
        }
    }

    Fixture fixture() throws Exception {
        String admin = unique("admin");
        UUID tenant = newTenant(admin);
        String ws = postJson(tenantPath(tenant, "/workspaces"), as(admin), Map.of("name", "Finance"), 201).get("id").asString();
        String project = postJson(tenantPath(tenant, "/workspaces/" + ws + "/projects"), as(admin), Map.of("name", "AP"), 201)
                .get("id").asString();
        return new Fixture(tenant, admin, ws, project);
    }

    String automation(Fixture f, String name) throws Exception {
        return postJson(tenantPath(f.tenant(), "/projects/" + f.project() + "/automations"), as(f.admin()),
                Map.of("name", name, "criticality", "MEDIUM"), 201).get("id").asString();
    }

    /** Totals invoice amounts and flags totals above the configured limit. */
    static Wf invoiceTotals() {
        return Wf.create()
                .in("invoices", "LIST", true).out("total", "NUMBER").out("flagged", "BOOLEAN")
                .var("sum", "NUMBER", "0")
                .param("limit", "NUMBER", "invoice.limit")
                .node("start", "start")
                .node("loop", "forEach", "items", "invoices", "itemVariable", "invoice", "itemType", "OBJECT")
                .node("add", "assign", "assignments", list(map("variable", "sum", "value", "sum + double(invoice.amount)")))
                .node("log", "log", "message", "'Total: ' + string(sum)")
                .node("end", "end", "outputs", map("total", "sum", "flagged", "sum > params.limit"))
                .link("start", "next", "loop").link("loop", "body", "add").link("loop", "done", "log")
                .link("log", "next", "end");
    }

    @Test
    void draftIsSavedReloadedValidatedAndPublishedAsAnImmutableVersion() throws Exception {
        Fixture f = fixture();
        String a = automation(f, "Invoice totals");

        // A new automation starts from the starter workflow, unsaved.
        JsonNode initial = getJson(f.path(a, "/workflow"), as(f.admin()), 200);
        assertThat(initial.get("saved").asBoolean()).isFalse();
        assertThat(initial.get("basedOn").asString()).isEqualTo("starter");
        assertThat(initial.get("issues").isEmpty()).isTrue();
        postJson(f.path(a, "/versions"), as(f.admin()), Map.of("draftVersion", 0), 409);

        // Malformed definitions are rejected outright; invalid ones are saved with their issues.
        JsonNode malformed = putJson(f.path(a, "/workflow"), as(f.admin()),
                Map.of("definition", map("schemaVersion", "1.0", "nodes", List.of(), "surprise", true)), 400);
        assertThat(malformed.get("type").asString()).endsWith(":invalid-definition");
        Map<String, Object> broken = Wf.create().node("start", "start").node("end", "end").asMap();
        JsonNode saved = putJson(f.path(a, "/workflow"), as(f.admin()), Map.of("definition", broken), 200);
        assertThat(saved.get("saved").asBoolean()).isTrue();
        assertThat(saved.get("version").asLong()).isZero();
        assertThat(saved.get("issues").findValuesAsString("code")).contains("unconnected-output");
        JsonNode refused = postJson(f.path(a, "/versions"), as(f.admin()), Map.of("draftVersion", 0), 422);
        assertThat(refused.get("type").asString()).endsWith(":workflow-invalid");
        assertThat(refused.get("issues").findValuesAsString("code")).contains("unconnected-output");

        // Creating the draft twice, or saving over a stale version, is a conflict.
        putJson(f.path(a, "/workflow"), as(f.admin()), Map.of("definition", broken), 409);
        putJson(f.path(a, "/workflow"), as(f.admin()), Map.of("definition", broken, "version", 7), 409);

        // Stateless validation reports type errors with node and field.
        Map<String, Object> typeError = Wf.create().var("n", "INTEGER", "0")
                .node("start", "start").node("set", "assign", "assignments", list(map("variable", "n", "value", "'text'")))
                .node("end", "end").link("start", "next", "set").link("set", "next", "end").asMap();
        JsonNode issues = postJson(f.path(a, "/workflow/validate"), as(f.admin()), Map.of("definition", typeError), 200);
        assertThat(issues.get(0).get("code").asString()).isEqualTo("type-mismatch");
        assertThat(issues.get(0).get("nodeId").asString()).isEqualTo("set");

        // Parameters must refer to configuration that exists (a warning until it does).
        saved = putJson(f.path(a, "/workflow"), as(f.admin()), Map.of("definition", invoiceTotals().asMap(), "version", 0), 200);
        assertThat(saved.get("issues").findValuesAsString("code")).containsExactly("unknown-config-key");
        putJson(tenantPath(f.tenant(), "/configuration"), as(f.admin()), Map.of("key", "invoice.limit", "value", 100), 200);
        JsonNode reloaded = getJson(f.path(a, "/workflow"), as(f.admin()), 200);
        assertThat(reloaded.get("issues").isEmpty()).isTrue();
        assertThat(reloaded.get("definition")).isEqualTo(saved.get("definition"));
        assertThat(reloaded.get("definitionHash").asString()).isEqualTo(saved.get("definitionHash").asString());

        // Publish v1. The stored definition hashes to the recorded hash after the round trip through jsonb.
        JsonNode v1 = postJson(f.path(a, "/versions"), as(f.admin()),
                Map.of("changeNotes", "First release", "draftVersion", 1), 201);
        assertThat(v1.get("versionNumber").asInt()).isEqualTo(1);
        assertThat(v1.get("status").asString()).isEqualTo("PUBLISHED");
        assertThat(v1.get("schemaVersion").asString()).isEqualTo("1.0");
        assertThat(v1.get("definitionHash").asString()).isEqualTo(saved.get("definitionHash").asString());
        JsonNode detail = getJson(f.path(a, "/versions/" + v1.get("id").asString()), as(f.admin()), 200);
        assertThat(codec.hash(codec.read(detail.get("definition")))).isEqualTo(v1.get("definitionHash").asString());

        // Publishing an unchanged draft is refused.
        JsonNode same = postJson(f.path(a, "/versions"), as(f.admin()), Map.of("draftVersion", 1), 409);
        assertThat(same.get("detail").asString()).contains("identical to version 1");

        // Change the draft, compare it with v1, publish v2.
        Wf changed = invoiceTotals().node("warn", "log", "level", "WARN", "message", "'Large total'");
        Map<String, Object> changedMap = changed.asMap();
        // reroute: log -> warn -> end
        @SuppressWarnings("unchecked")
        List<Map<String, Object>> connections = (List<Map<String, Object>>) changedMap.get("connections");
        connections.removeIf(c -> c.get("source").equals("log"));
        connections.add(map("source", "log", "sourcePort", "next", "target", "warn"));
        connections.add(map("source", "warn", "sourcePort", "next", "target", "end"));
        saved = putJson(f.path(a, "/workflow"), as(f.admin()), Map.of("definition", changedMap, "version", 1), 200);
        assertThat(saved.get("latestVersion").asInt()).isEqualTo(1);
        assertThat(saved.get("latestVersionHash").asString()).isNotEqualTo(saved.get("definitionHash").asString());
        JsonNode comparison = getJson(f.path(a, "/workflow/compare?from=" + v1.get("id").asString() + "&to=draft"),
                as(f.admin()), 200);
        assertThat(comparison.get("fromLabel").asString()).isEqualTo("v1");
        assertThat(comparison.get("result").get("changes").findValuesAsString("key"))
                .containsExactly("warn", "log:next → end", "log:next → warn", "warn:next → end");
        JsonNode v2 = postJson(f.path(a, "/versions"), as(f.admin()), Map.of("changeNotes", "Warn", "draftVersion", 2), 201);
        assertThat(v2.get("versionNumber").asInt()).isEqualTo(2);

        // Export downloads canonical JSON that reads back to the same hash.
        MvcResult export = mvc.perform(get(f.path(a, "/workflow/export?source=" + v2.get("id").asString()))
                .with(as(f.admin()))).andReturn();
        assertThat(export.getResponse().getStatus()).isEqualTo(200);
        assertThat(export.getResponse().getHeader("Content-Disposition"))
                .contains("attachment").contains("invoice-totals-v2.workflow.json");
        assertThat(codec.hash(codec.read(export.getResponse().getContentAsString())))
                .isEqualTo(v2.get("definitionHash").asString());

        // The database itself refuses to change or delete a published definition.
        try (Connection c = ownerConnection(); Statement s = c.createStatement()) {
            assertThatThrownBy(() -> s.executeUpdate("update automation_version set definition = '{}'::jsonb"
                    + " where id = '" + v1.get("id").asString() + "'"))
                    .isInstanceOf(SQLException.class).hasMessageContaining("immutable");
            s.execute("set role studio_app");
            assertThatThrownBy(() -> s.executeUpdate("delete from automation_version where id = '"
                    + v1.get("id").asString() + "'"))
                    .isInstanceOf(SQLException.class).hasMessageContaining("permission denied");
        }

        JsonNode audit = getJson(tenantPath(f.tenant(), "/audit-events?resourceType=automation&resourceId=" + a),
                as(f.admin()), 200);
        assertThat(audit.findValuesAsString("action")).contains("WORKFLOW_DRAFT_SAVED", "AUTOMATION_VERSION_PUBLISHED");
    }

    @Test
    void debugRunsExecuteOnTheServerWithConfigurationBreakpointsAndSubWorkflows() throws Exception {
        Fixture f = fixture();
        String a = automation(f, "Invoice totals");
        String prod = postJson(tenantPath(f.tenant(), "/environments"), as(f.admin()),
                Map.of("name", "Production", "type", "PRODUCTION"), 201).get("id").asString();
        putJson(tenantPath(f.tenant(), "/configuration"), as(f.admin()), Map.of("key", "invoice.limit", "value", 100), 200);
        putJson(tenantPath(f.tenant(), "/configuration"), as(f.admin()),
                Map.of("key", "invoice.limit", "environmentId", prod, "value", 1000), 200);
        Map<String, Object> inputs = Map.of("invoices", List.of(map("amount", 150), map("amount", 50.5)));

        // Default configuration: 200.5 > 100.
        JsonNode run = postJson(f.path(a, "/workflow/debug-runs"), as(f.admin()),
                Map.of("definition", invoiceTotals().asMap(), "inputs", inputs), 200);
        JsonNode trace = run.get("trace");
        assertThat(trace.get("status").asString()).isEqualTo("COMPLETED");
        assertThat(trace.get("outputs").get("total").asDouble()).isEqualTo(200.5);
        assertThat(trace.get("outputs").get("flagged").asBoolean()).isTrue();
        assertThat(trace.get("logs").get(0).get("message").asString()).isEqualTo("Total: 200.5");

        // The production override applies when running against production.
        run = postJson(f.path(a, "/workflow/debug-runs"), as(f.admin()),
                Map.of("definition", invoiceTotals().asMap(), "inputs", inputs, "environmentId", prod), 200);
        assertThat(run.get("trace").get("outputs").get("flagged").asBoolean()).isFalse();

        // Breakpoints pause with the variables at that point; continuing replays past earlier hits.
        run = postJson(f.path(a, "/workflow/debug-runs"), as(f.admin()), Map.of("definition", invoiceTotals().asMap(),
                "inputs", inputs, "breakpoints", List.of("add"), "skipBreakpointHits", 1), 200);
        assertThat(run.get("trace").get("status").asString()).isEqualTo("PAUSED");
        assertThat(run.get("trace").get("pausedAt").get("breakpointHit").asInt()).isEqualTo(2);
        JsonNode paused = run.get("trace").get("steps").get(run.get("trace").get("steps").size() - 1);
        assertThat(paused.get("variables").get("sum").asDouble()).isEqualTo(150.0);

        // Invalid definitions and bad inputs are reported, not run.
        JsonNode invalid = postJson(f.path(a, "/workflow/debug-runs"), as(f.admin()),
                Map.of("definition", Wf.create().node("start", "start").asMap()), 422);
        assertThat(invalid.get("issues").isEmpty()).isFalse();
        run = postJson(f.path(a, "/workflow/debug-runs"), as(f.admin()),
                Map.of("definition", invoiceTotals().asMap(), "inputs", Map.of()), 200);
        assertThat(run.get("trace").get("error").get("code").asString()).isEqualTo("InvalidInput");

        // A published sub-workflow can be invoked from another automation's draft.
        String child = automation(f, "Approval check");
        Map<String, Object> callee = Wf.create().in("amount", "NUMBER", true).out("approved", "BOOLEAN")
                .node("start", "start").node("end", "end", "outputs", map("approved", "amount < 500.0"))
                .link("start", "next", "end").asMap();
        putJson(f.path(child, "/workflow"), as(f.admin()), Map.of("definition", callee), 200);
        postJson(f.path(child, "/versions"), as(f.admin()), Map.of("draftVersion", 0), 201);
        Map<String, Object> caller = Wf.create().in("amount", "NUMBER", true).out("ok", "BOOLEAN")
                .var("approved", "BOOLEAN", "")
                .node("start", "start")
                .node("call", "invokeWorkflow", "automationId", child, "version", 1,
                        "inputs", map("amount", "amount"), "outputs", map("approved", "approved"))
                .node("end", "end", "outputs", map("ok", "approved"))
                .link("start", "next", "call").link("call", "next", "end").asMap();
        run = postJson(f.path(a, "/workflow/debug-runs"), as(f.admin()),
                Map.of("definition", caller, "inputs", Map.of("amount", 120)), 200);
        assertThat(run.get("trace").get("status").asString()).isEqualTo("COMPLETED");
        assertThat(run.get("trace").get("outputs").get("ok").asBoolean()).isTrue();
        assertThat(run.get("trace").get("steps").findValuesAsString("workflow")).contains("Approval check v1");

        // Referencing a version that is not published is a validation error.
        JsonNode missing = postJson(f.path(a, "/workflow/validate"), as(f.admin()), Map.of("definition",
                Wf.create().node("start", "start").node("call", "invokeWorkflow", "automationId", child, "version", 9)
                        .node("end", "end").link("start", "next", "call").link("call", "next", "end").asMap()), 200);
        assertThat(missing.findValuesAsString("code")).contains("unknown-subworkflow");

        JsonNode audit = getJson(tenantPath(f.tenant(), "/audit-events?resourceType=automation&resourceId=" + a),
                as(f.admin()), 200);
        assertThat(audit.findValuesAsString("action")).contains("WORKFLOW_DEBUG_RUN");
    }

    @Test
    void permissionsAndTenantBoundariesApplyToTheStudio() throws Exception {
        Fixture f = fixture();
        String a = automation(f, "Invoice totals");
        String viewer = unique("viewer");
        String viewerId = postJson(tenantPath(f.tenant(), "/members"), as(f.admin()),
                Map.of("email", viewer, "displayName", "Viewer"), 201).get("userId").asString();
        postJson(tenantPath(f.tenant(), "/role-assignments"), as(f.admin()),
                Map.of("roleId", "00000000-0000-7000-8000-000000000003", "userId", viewerId), 201);

        Map<String, Object> starter = getJson(f.path(a, "/workflow"), as(viewer), 200).get("definition")
                .propertyStream().collect(java.util.stream.Collectors.toMap(Map.Entry::getKey, e -> (Object) e.getValue()));
        getJson(tenantPath(f.tenant(), "/studio/catalog"), as(viewer), 200);
        putJson(f.path(a, "/workflow"), as(viewer), Map.of("definition", starter), 403);
        postJson(f.path(a, "/workflow/debug-runs"), as(viewer), Map.of("definition", starter), 403);
        postJson(f.path(a, "/versions"), as(viewer), Map.of("draftVersion", 0), 403);

        // Another tenant's administrator cannot reach this automation's workflow, through either tenant.
        String other = unique("other");
        UUID otherTenant = newTenant(other);
        getJson(tenantPath(otherTenant, "/automations/" + a + "/workflow"), as(other), 404);
        getJson(tenantPath(f.tenant(), "/automations/" + a + "/workflow"), as(other), 404);
    }

    @Test
    void catalogDescribesActivitiesAndTheirRuntimeAvailability() throws Exception {
        Fixture f = fixture();
        JsonNode catalog = getJson(tenantPath(f.tenant(), "/studio/catalog"), as(f.admin()), 200);
        assertThat(catalog.get("schemaVersion").asString()).isEqualTo("1.0");
        assertThat(catalog.get("activities").findValuesAsString("type")).contains("start", "end", "assign", "if",
                "switch", "forEach", "while", "parallel", "tryCatch", "throw", "delay", "log", "invokeWorkflow",
                "httpRequest", "humanApproval");
        JsonNode http = catalog.get("activities").valueStream()
                .filter(n -> n.get("type").asString().equals("httpRequest")).findFirst().orElseThrow();
        assertThat(http.get("runtime").asString()).isEqualTo("DESIGN_ONLY");
        assertThat(catalog.get("dataTypes").toString()).contains("NUMBER");
    }
}
