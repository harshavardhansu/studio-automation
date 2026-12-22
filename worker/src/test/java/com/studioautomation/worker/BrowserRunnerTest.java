package com.studioautomation.worker;

import static org.assertj.core.api.Assertions.assertThat;
import static org.junit.jupiter.api.Assumptions.assumeTrue;

import java.io.IOException;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.Arrays;
import java.util.List;
import java.util.Map;

import com.sun.net.httpserver.HttpServer;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;

/**
 * Drives the real, installed Chrome against a page served locally. Skipped when Chrome is not
 * installed.
 */
class BrowserRunnerTest {

    static HttpServer server;
    static String base;

    static final String FORM = """
            <!doctype html><html><head><title>Vendor portal</title></head><body>
            <h1>Register vendor</h1>
            <form id="f"><label>Name <input id="name"></label>
            <label>Country <select id="country"><option value="IN">India</option><option value="DE">Germany</option></select></label>
            <label><input type="checkbox" id="terms"> I accept</label>
            <button id="submit" type="button">Submit</button></form>
            <p id="result" hidden></p>
            <script>
            document.getElementById('submit').addEventListener('click', () => {
              const r = document.getElementById('result');
              if (!document.getElementById('terms').checked) { r.textContent = 'Please accept the terms'; r.hidden = false; return; }
              r.textContent = 'Processing...';
              r.hidden = false;
              setTimeout(() => {
                r.textContent = 'Registered ' + document.getElementById('name').value + ' ('
                  + document.getElementById('country').value + ') as VEN-1042';
                r.hidden = false;
              }, 300);
            });
            </script></body></html>""";

    @BeforeAll
    static void start() throws IOException {
        server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.createContext("/", exchange -> {
            byte[] body = FORM.getBytes(StandardCharsets.UTF_8);
            exchange.getResponseHeaders().add("Content-Type", "text/html; charset=utf-8");
            exchange.sendResponseHeaders(200, body.length);
            exchange.getResponseBody().write(body);
            exchange.close();
        });
        server.start();
        base = "http://127.0.0.1:" + server.getAddress().getPort() + "/";
    }

    @AfterAll
    static void stop() {
        server.stop(0);
    }

    static Map<String, Object> task(List<Map<String, Object>> steps) {
        return Map.of("type", "browser", "startUrl", base, "browser", "chrome", "headless", true, "steps", steps);
    }

    static Map<String, Object> step(String action, String selector, String value) {
        java.util.HashMap<String, Object> s = new java.util.HashMap<>();
        s.put("action", action);
        if (selector != null) {
            s.put("selector", selector);
        }
        if (value != null) {
            s.put("value", value);
        }
        return s;
    }

    @Test
    void fillsAFormVerifiesTheOutcomeAndKeepsScreenshots() {
        assumeTrue(WorkerMain.installedBrowsers().contains("chrome"), "Chrome is not installed");
        Map<String, Object> extract = step("extractText", "#result", null);
        extract.put("name", "confirmation");
        BrowserRunner.Result result = new BrowserRunner(Duration.ofSeconds(10)).run(task(List.of(
                step("fill", "#name", "Acme Supplies"),
                step("select", "#country", "DE"),
                step("check", "#terms", null),
                step("click", "#submit", null),
                step("expectText", "#result", "VEN-1042"),
                extract)), () -> false);

        assertThat(result.succeeded()).as(result.errorMessage()).isTrue();
        @SuppressWarnings("unchecked")
        Map<String, Object> extracted = (Map<String, Object>) result.outputs().get("extracted");
        assertThat(extracted.get("confirmation")).isEqualTo("Registered Acme Supplies (DE) as VEN-1042");
        assertThat(result.outputs().get("title")).isEqualTo("Vendor portal");
        assertThat(result.evidence()).hasSize(1);
        assertThat(result.evidence().getFirst().name()).isEqualTo("final");
        assertThat(Arrays.copyOf(result.evidence().getFirst().content(), 4))
                .containsExactly((byte) 0x89, 'P', 'N', 'G');
        assertThat(result.log()).isNotEmpty();
    }

    @Test
    void aFailedExpectationIsReportedWithAScreenshot() {
        assumeTrue(WorkerMain.installedBrowsers().contains("chrome"), "Chrome is not installed");
        BrowserRunner.Result result = new BrowserRunner(Duration.ofSeconds(5)).run(task(List.of(
                step("fill", "#name", "Acme"),
                step("click", "#submit", null),
                step("expectText", "#result", "VEN-"))), () -> false);

        assertThat(result.succeeded()).isFalse();
        assertThat(result.errorCode()).isEqualTo("ExpectationFailed");
        assertThat(result.errorMessage()).contains("step 3").contains("Please accept the terms");
        assertThat(result.infrastructureFailure()).isFalse();
        assertThat(result.evidence()).extracting(BrowserRunner.Evidence::name).containsExactly("failure");
    }

    @Test
    void aMissingElementTimesOutAsABrowserActionFailure() {
        assumeTrue(WorkerMain.installedBrowsers().contains("chrome"), "Chrome is not installed");
        BrowserRunner.Result result = new BrowserRunner(Duration.ofSeconds(2)).run(task(List.of(
                step("click", "#does-not-exist", null))), () -> false);

        assertThat(result.succeeded()).isFalse();
        assertThat(result.errorCode()).isEqualTo("BrowserActionFailed");
        assertThat(result.errorMessage()).contains("timed out");
    }

    @Test
    void cancellationStopsBeforeTheNextStep() {
        assumeTrue(WorkerMain.installedBrowsers().contains("chrome"), "Chrome is not installed");
        BrowserRunner.Result result = new BrowserRunner(Duration.ofSeconds(5)).run(task(List.of(
                step("fill", "#name", "Acme"))), () -> true);

        assertThat(result.succeeded()).isFalse();
        assertThat(result.errorCode()).isEqualTo("Cancelled");
    }

    @Test
    void aBrowserThatCannotStartIsAnInfrastructureFailure() {
        BrowserRunner.Result result = new BrowserRunner(Duration.ofSeconds(5), () -> {
            throw new IllegalStateException("driver missing");
        }).run(task(List.of()), () -> false);

        assertThat(result.succeeded()).isFalse();
        assertThat(result.infrastructureFailure()).isTrue();
        assertThat(result.errorCode()).isEqualTo("WorkerInfrastructureFailure");
    }

    @Test
    void invalidTasksAreRefusedWithoutStartingABrowser() {
        BrowserRunner.Result result = new BrowserRunner(Duration.ofSeconds(5), () -> {
            throw new AssertionError("must not start");
        }).run(Map.of("type", "browser", "startUrl", "file:///etc/passwd", "steps", List.of()), () -> false);

        assertThat(result.succeeded()).isFalse();
        assertThat(result.errorCode()).isEqualTo("InvalidTask");
    }
}
