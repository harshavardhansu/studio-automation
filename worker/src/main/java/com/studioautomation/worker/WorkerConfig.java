package com.studioautomation.worker;

import java.io.IOException;
import java.net.URI;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.UUID;

/**
 * The worker's registration, stored in {@code worker.json} in the worker home folder. The secret is
 * stored only in protected form (DPAPI on Windows).
 */
record WorkerConfig(URI server, UUID workerId, UUID tenantId, String name, String pool, String protectedSecret) {

    static Path defaultHome() {
        String localAppData = System.getenv("LOCALAPPDATA");
        return localAppData != null ? Path.of(localAppData, "StudioAutomation", "worker")
                : Path.of(System.getProperty("user.home"), ".studio-worker");
    }

    static WorkerConfig load(Path home) throws IOException {
        Path file = home.resolve("worker.json");
        if (!Files.exists(file)) {
            throw new IOException("This worker is not registered yet (" + file + " is missing). Run 'register' first.");
        }
        @SuppressWarnings("unchecked")
        Map<String, Object> m = ControlPlane.mapper().readValue(file.toFile(), Map.class);
        return new WorkerConfig(URI.create(String.valueOf(m.get("server"))), UUID.fromString(String.valueOf(m.get("workerId"))),
                UUID.fromString(String.valueOf(m.get("tenantId"))), String.valueOf(m.get("name")),
                String.valueOf(m.get("pool")), String.valueOf(m.get("protectedSecret")));
    }

    void save(Path home) throws IOException {
        Files.createDirectories(home);
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("server", server.toString());
        m.put("workerId", workerId.toString());
        m.put("tenantId", tenantId.toString());
        m.put("name", name);
        m.put("pool", pool);
        m.put("protection", "dpapi-current-user");
        m.put("protectedSecret", protectedSecret);
        Path tmp = home.resolve("worker.json.tmp");
        ControlPlane.mapper().writerWithDefaultPrettyPrinter().writeValue(tmp.toFile(), m);
        Files.move(tmp, home.resolve("worker.json"), java.nio.file.StandardCopyOption.REPLACE_EXISTING,
                java.nio.file.StandardCopyOption.ATOMIC_MOVE);
    }
}
