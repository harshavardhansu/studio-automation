package com.studioautomation.worker;

import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.net.InetAddress;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;

/**
 * Command line of the worker program.
 *
 * <pre>
 * studio-worker register --server http://localhost:8080 --key -      (reads the key from standard input)
 * studio-worker run [--slots 1] [--session attended|unattended]
 * studio-worker version
 * </pre>
 * {@code --home DIR} overrides the worker folder (default %LOCALAPPDATA%\StudioAutomation\worker).
 */
public final class WorkerMain {

    public static final String VERSION = "0.1.0";

    private WorkerMain() {
    }

    public static void main(String[] args) throws Exception {
        Map<String, String> options = options(args);
        String command = args.length == 0 ? "help" : args[0];
        Path home = options.containsKey("home") ? Path.of(options.get("home")) : WorkerConfig.defaultHome();
        switch (command) {
            case "register" -> register(home, options);
            case "run" -> run(home, options);
            case "version" -> System.out.println("studio-worker " + VERSION);
            default -> {
                System.out.println("Usage: studio-worker register --server URL --key KEY|- | run [--slots N]"
                        + " [--session attended|unattended] | version   (all accept --home DIR)");
                if (!"help".equals(command)) {
                    System.exit(2);
                }
            }
        }
    }

    private static void register(Path home, Map<String, String> options) throws Exception {
        String server = require(options, "server");
        String key = require(options, "key");
        if ("-".equals(key)) {
            key = new BufferedReader(new InputStreamReader(System.in, StandardCharsets.UTF_8)).readLine();
        }
        Map<String, Object> agent = report(options);
        Map<String, Object> r = ControlPlane.register(URI.create(server), key.strip(), agent);
        String secret = String.valueOf(r.get("secret"));
        WorkerConfig config = new WorkerConfig(URI.create(server), UUID.fromString(String.valueOf(r.get("workerId"))),
                UUID.fromString(String.valueOf(r.get("tenantId"))), String.valueOf(r.get("name")),
                String.valueOf(r.get("pool")), SecretProtection.protect(secret));
        config.save(home);
        System.out.println("Registered as worker '" + config.name() + "' (pool " + config.pool() + "). Settings: "
                + home.resolve("worker.json") + "; the secret is encrypted with Windows DPAPI.");
    }

    private static void run(Path home, Map<String, String> options) throws Exception {
        WorkerConfig config = WorkerConfig.load(home);
        String secret = SecretProtection.unprotect(config.protectedSecret());
        Map<String, Object> agent = report(options);
        int slots = (Integer) agent.get("slots");
        Agent.log("studio-worker " + VERSION + " starting as '" + config.name() + "' against " + config.server());
        new Agent(new ControlPlane(config.server(), config.workerId(), secret), agent,
                new BrowserRunner(Duration.ofSeconds(15)), slots, Duration.ofSeconds(10), Duration.ofSeconds(60)).run();
    }

    /** What the worker reports about itself. */
    static Map<String, Object> report(Map<String, String> options) {
        List<String> capabilities = new ArrayList<>();
        List<String> browsers = installedBrowsers();
        if (!browsers.isEmpty()) {
            capabilities.add("browser");
            browsers.forEach(b -> capabilities.add("browser:" + b));
        }
        String session = options.getOrDefault("session", System.getenv("SESSIONNAME") != null ? "attended" : "unattended");
        Map<String, Object> r = new LinkedHashMap<>();
        r.put("capabilities", capabilities);
        r.put("agentVersion", VERSION);
        r.put("os", System.getProperty("os.name") + " " + System.getProperty("os.version") + " ("
                + System.getProperty("os.arch") + ")");
        r.put("hostName", hostName());
        r.put("sessionType", "attended".equalsIgnoreCase(session) ? "ATTENDED" : "UNATTENDED");
        r.put("slots", Math.clamp(Integer.parseInt(options.getOrDefault("slots", "1")), 1, 16));
        return r;
    }

    static List<String> installedBrowsers() {
        List<String> found = new ArrayList<>();
        if (SecretProtection.windows()) {
            String[] roots = {System.getenv("ProgramFiles"), System.getenv("ProgramFiles(x86)"), System.getenv("LOCALAPPDATA")};
            if (exists(roots, "Google\\Chrome\\Application\\chrome.exe")) {
                found.add("chrome");
            }
            if (exists(roots, "Microsoft\\Edge\\Application\\msedge.exe")) {
                found.add("msedge");
            }
        } else {
            if (Files.exists(Path.of("/usr/bin/google-chrome")) || Files.exists(Path.of("/opt/google/chrome/chrome"))) {
                found.add("chrome");
            }
            if (Files.exists(Path.of("/usr/bin/microsoft-edge")) || Files.exists(Path.of("/opt/microsoft/msedge/msedge"))) {
                found.add("msedge");
            }
        }
        return found;
    }

    private static boolean exists(String[] roots, String relative) {
        for (String root : roots) {
            if (root != null && Files.exists(Path.of(root, relative))) {
                return true;
            }
        }
        return false;
    }

    private static String hostName() {
        try {
            return InetAddress.getLocalHost().getHostName();
        } catch (Exception e) {
            return "unknown";
        }
    }

    private static Map<String, String> options(String[] args) {
        Map<String, String> m = new LinkedHashMap<>();
        for (int i = 1; i < args.length; i++) {
            if (args[i].startsWith("--") && i + 1 < args.length) {
                m.put(args[i].substring(2), args[++i]);
            }
        }
        return m;
    }

    private static String require(Map<String, String> options, String name) {
        String v = options.get(name);
        if (v == null || v.isBlank()) {
            throw new IllegalArgumentException("--" + name + " is required.");
        }
        return v;
    }
}
