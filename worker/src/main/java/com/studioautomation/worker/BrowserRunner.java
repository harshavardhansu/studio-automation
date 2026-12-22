package com.studioautomation.worker;

import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.function.Supplier;
import java.util.stream.Stream;

import com.microsoft.playwright.Browser;
import com.microsoft.playwright.BrowserContext;
import com.microsoft.playwright.BrowserType;
import com.microsoft.playwright.Locator;
import com.microsoft.playwright.Page;
import com.microsoft.playwright.Playwright;
import com.microsoft.playwright.PlaywrightException;
import com.microsoft.playwright.TimeoutError;

/**
 * Runs one browser task (ADR-0007): a fresh browser and context, the declared steps, and
 * screenshots as evidence. The task payload contains only concrete values; nothing is evaluated
 * here. Every task gets its own download folder, deleted afterwards.
 */
public final class BrowserRunner {

    /** Evidence collected while running; uploaded by the agent. */
    public record Evidence(String kind, String name, byte[] content) {
    }

    /**
     * The outcome of a task. {@code infrastructureFailure}: the worker could not run it at all (for
     * example the browser would not start), as opposed to the target system behaving unexpectedly.
     */
    public record Result(boolean succeeded, Map<String, Object> outputs, String errorCode, String errorMessage,
                         boolean infrastructureFailure, List<Evidence> evidence, List<String> log) {
    }

    public static final int MAX_STEPS = 100;
    public static final int MAX_SCREENSHOTS = 15;

    private final Duration stepTimeout;
    private final Supplier<Playwright> playwrightFactory;

    public BrowserRunner(Duration stepTimeout) {
        this(stepTimeout, BrowserRunner::createPlaywright);
    }

    BrowserRunner(Duration stepTimeout, Supplier<Playwright> playwrightFactory) {
        this.stepTimeout = stepTimeout;
        this.playwrightFactory = playwrightFactory;
    }

    static Playwright createPlaywright() {
        // Use the browsers installed on the machine; never download browser binaries at runtime.
        return Playwright.create(new Playwright.CreateOptions().setEnv(Map.of("PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD", "1")));
    }

    /** Stops a running task from another thread (cancellation). */
    public interface Cancellation {
        boolean cancelled();
    }

    @SuppressWarnings("unchecked")
    public Result run(Map<String, Object> payload, Cancellation cancellation) {
        List<Evidence> evidence = new ArrayList<>();
        List<String> log = new ArrayList<>();
        Map<String, Object> extracted = new LinkedHashMap<>();
        String startUrl = String.valueOf(payload.get("startUrl"));
        String channel = "msedge".equals(payload.get("browser")) ? "msedge" : "chrome";
        boolean headless = !Boolean.FALSE.equals(payload.get("headless"));
        List<Map<String, Object>> steps = payload.get("steps") instanceof List<?> l
                ? (List<Map<String, Object>>) l : List.of();
        if (!startUrl.matches("^https?://\\S+$")) {
            return failure("InvalidTask", "The start URL must be an http or https URL.", false, evidence, log);
        }
        if (steps.size() > MAX_STEPS) {
            return failure("InvalidTask", "A task may have at most " + MAX_STEPS + " steps.", false, evidence, log);
        }
        Path downloads = null;
        Playwright playwright;
        Browser browser;
        try {
            downloads = Files.createTempDirectory("studio-worker-");
            playwright = playwrightFactory.get();
        } catch (Exception e) {
            return failure("WorkerInfrastructureFailure", "Playwright could not start: " + message(e), true, evidence, log);
        }
        try {
            try {
                browser = playwright.chromium().launch(new BrowserType.LaunchOptions().setChannel(channel)
                        .setHeadless(headless).setDownloadsPath(downloads));
            } catch (PlaywrightException e) {
                return failure("WorkerInfrastructureFailure", "The " + channel + " browser could not start: "
                        + firstLine(e), true, evidence, log);
            }
            try (BrowserContext context = browser.newContext(new Browser.NewContextOptions().setAcceptDownloads(true)
                    .setViewportSize(1280, 800))) {
                context.setDefaultTimeout(stepTimeout.toMillis());
                context.setDefaultNavigationTimeout(stepTimeout.toMillis() * 2);
                Page page = context.newPage();
                int index = 0;
                String current = "open " + startUrl;
                try {
                    log.add(stamp() + " goto " + startUrl);
                    page.navigate(startUrl);
                    for (Map<String, Object> step : steps) {
                        index++;
                        if (cancellation.cancelled()) {
                            log.add(stamp() + " cancelled before step " + index);
                            return failure("Cancelled", "The task was cancelled.", false, evidence, log);
                        }
                        String action = String.valueOf(step.get("action"));
                        String selector = step.get("selector") == null ? null : String.valueOf(step.get("selector"));
                        String value = step.get("value") == null ? null : String.valueOf(step.get("value"));
                        current = "step " + index + " (" + action + (selector == null ? "" : " " + selector) + ")";
                        log.add(stamp() + " " + current);
                        perform(page, action, selector, value, step, extracted, evidence);
                    }
                    // Every task leaves evidence of where it ended, unless its last step already
                    // captured exactly that.
                    if (steps.isEmpty() || !"screenshot".equals(String.valueOf(steps.getLast().get("action")))) {
                        screenshot(page, "final", evidence);
                    }
                    Map<String, Object> outputs = new LinkedHashMap<>();
                    outputs.put("extracted", extracted);
                    outputs.put("url", page.url());
                    outputs.put("title", page.title());
                    log.add(stamp() + " finished " + steps.size() + " steps");
                    return new Result(true, outputs, null, null, false, evidence, log);
                } catch (ExpectationFailed e) {
                    safeScreenshot(page, "failure", evidence);
                    log.add(stamp() + " expectation failed: " + e.getMessage());
                    return failure("ExpectationFailed", current + ": " + e.getMessage(), false, evidence, log);
                } catch (TimeoutError e) {
                    safeScreenshot(page, "failure", evidence);
                    log.add(stamp() + " timeout: " + firstLine(e));
                    return failure("BrowserActionFailed", current + " timed out after " + stepTimeout.toSeconds()
                            + " s: " + firstLine(e), false, evidence, log);
                } catch (PlaywrightException e) {
                    safeScreenshot(page, "failure", evidence);
                    log.add(stamp() + " failed: " + firstLine(e));
                    return failure("BrowserActionFailed", current + " failed: " + firstLine(e), false, evidence, log);
                }
            } finally {
                browser.close();
            }
        } finally {
            playwright.close();
            deleteQuietly(downloads);
        }
    }

    private static final class ExpectationFailed extends RuntimeException {
        ExpectationFailed(String message) {
            super(message);
        }
    }

    private void perform(Page page, String action, String selector, String value, Map<String, Object> step,
                         Map<String, Object> extracted, List<Evidence> evidence) {
        switch (action) {
            case "goto" -> {
                if (value == null || !value.matches("^https?://\\S+$")) {
                    throw new ExpectationFailed("goto needs an http or https URL.");
                }
                page.navigate(value);
            }
            case "click" -> page.locator(selector).first().click();
            case "fill" -> page.locator(selector).first().fill(value == null ? "" : value);
            case "select" -> page.locator(selector).first().selectOption(value);
            case "check" -> page.locator(selector).first().check();
            case "press" -> page.locator(selector).first().press(value);
            case "waitFor" -> page.locator(selector).first().waitFor();
            case "expectVisible" -> {
                Locator l = page.locator(selector).first();
                try {
                    l.waitFor(new Locator.WaitForOptions().setState(
                            com.microsoft.playwright.options.WaitForSelectorState.VISIBLE));
                } catch (TimeoutError e) {
                    throw new ExpectationFailed(selector + " is not visible.");
                }
            }
            case "expectText" -> {
                Locator l = page.locator(selector).first();
                String text;
                try {
                    l.waitFor();
                    text = l.innerText();
                } catch (TimeoutError e) {
                    throw new ExpectationFailed(selector + " was not found.");
                }
                // Pages often show interim text ("Processing...") before the outcome, so keep
                // re-reading until the text matches or the step timeout passes.
                long deadline = System.nanoTime() + stepTimeout.toNanos();
                while (value != null && !text.contains(value) && System.nanoTime() < deadline) {
                    page.waitForTimeout(100);
                    try {
                        text = l.innerText(new Locator.InnerTextOptions().setTimeout(1_000));
                    } catch (TimeoutError e) {
                        text = "";
                    }
                }
                if (value == null || !text.contains(value)) {
                    throw new ExpectationFailed("expected " + selector + " to contain \"" + value + "\" but it was \""
                            + abbreviate(text, 200) + "\".");
                }
            }
            case "extractText" -> {
                String name = String.valueOf(step.get("name"));
                extracted.put(name, abbreviate(page.locator(selector).first().innerText().strip(), 10_000));
            }
            case "screenshot" -> {
                Object name = step.get("name");
                screenshot(page, name == null || String.valueOf(name).isBlank() ? "step" : String.valueOf(name), evidence);
            }
            default -> throw new ExpectationFailed("Unknown action '" + action + "'.");
        }
    }

    private static void screenshot(Page page, String name, List<Evidence> evidence) {
        if (evidence.stream().filter(e -> "SCREENSHOT".equals(e.kind())).count() >= MAX_SCREENSHOTS) {
            return;
        }
        evidence.add(new Evidence("SCREENSHOT", name, page.screenshot(new Page.ScreenshotOptions().setFullPage(false))));
    }

    private static void safeScreenshot(Page page, String name, List<Evidence> evidence) {
        try {
            screenshot(page, name, evidence);
        } catch (RuntimeException ignored) {
            // the page may be gone; the failure is still reported
        }
    }

    private static Result failure(String code, String message, boolean infrastructure, List<Evidence> evidence,
                                  List<String> log) {
        return new Result(false, Map.of(), code, message, infrastructure, evidence, log);
    }

    private static String firstLine(Throwable e) {
        String m = message(e);
        int nl = m.indexOf('\n');
        return abbreviate(nl < 0 ? m : m.substring(0, nl), 500);
    }

    private static String message(Throwable e) {
        return e.getMessage() == null ? e.getClass().getSimpleName() : e.getMessage();
    }

    private static String abbreviate(String s, int max) {
        return s.length() <= max ? s : s.substring(0, max) + "…";
    }

    private static String stamp() {
        return java.time.Instant.now().toString();
    }

    private static void deleteQuietly(Path dir) {
        if (dir == null) {
            return;
        }
        try (Stream<Path> paths = Files.walk(dir)) {
            paths.sorted(Comparator.reverseOrder()).forEach(p -> p.toFile().delete());
        } catch (Exception ignored) {
            // temporary folder; best effort
        }
    }
}
