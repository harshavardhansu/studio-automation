package com.studioautomation.worker;

import java.io.IOException;
import java.net.URI;
import java.net.URLEncoder;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.UUID;

import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;

/** HTTP client for the worker API of the control plane ({@code /api/v1/worker/**}). */
public final class ControlPlane {

    public static final class ApiError extends IOException {
        final int status;

        ApiError(int status, String body) {
            super("HTTP " + status + ": " + abbreviate(body));
            this.status = status;
        }

        public int status() {
            return status;
        }
    }

    private static final ObjectMapper MAPPER = new ObjectMapper();

    private final URI server;
    private final HttpClient http;
    private final String authorization;

    public ControlPlane(URI server, UUID workerId, String secret) {
        this.server = server;
        this.http = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(10)).build();
        this.authorization = workerId == null ? null : "Worker " + workerId + "." + secret;
    }

    public static Map<String, Object> register(URI server, String key, Map<String, Object> agent)
            throws IOException, InterruptedException {
        ControlPlane anonymous = new ControlPlane(server, null, null);
        return anonymous.postJson("/api/v1/worker/register", Map.of("registrationKey", key, "agent", agent),
                Duration.ofSeconds(30)).orElseThrow();
    }

    public Map<String, Object> heartbeat(Map<String, Object> agent, List<UUID> running)
            throws IOException, InterruptedException {
        return postJson("/api/v1/worker/heartbeat", Map.of("agent", agent, "runningTaskIds", running),
                Duration.ofSeconds(20)).orElseThrow();
    }

    public Optional<Map<String, Object>> claim(int waitSeconds) throws IOException, InterruptedException {
        return postJson("/api/v1/worker/tasks/claim?waitSeconds=" + waitSeconds, null,
                Duration.ofSeconds(waitSeconds + 15L));
    }

    public Map<String, Object> start(UUID taskId) throws IOException, InterruptedException {
        return postJson("/api/v1/worker/tasks/" + taskId + "/start", null, Duration.ofSeconds(20)).orElseThrow();
    }

    public Map<String, Object> evidence(UUID taskId, String kind, String name, byte[] content)
            throws IOException, InterruptedException {
        String type = "SCREENSHOT".equals(kind) ? "image/png" : "text/plain; charset=utf-8";
        HttpRequest request = request("/api/v1/worker/tasks/" + taskId + "/evidence?kind=" + kind + "&name="
                + URLEncoder.encode(name, StandardCharsets.UTF_8), Duration.ofSeconds(60))
                .header("Content-Type", type).POST(HttpRequest.BodyPublishers.ofByteArray(content)).build();
        return send(request).orElseThrow();
    }

    public Map<String, Object> result(UUID taskId, Map<String, Object> result) throws IOException, InterruptedException {
        return postJson("/api/v1/worker/tasks/" + taskId + "/result", result, Duration.ofSeconds(30)).orElseThrow();
    }

    private Optional<Map<String, Object>> postJson(String path, Object body, Duration timeout)
            throws IOException, InterruptedException {
        HttpRequest.Builder b = request(path, timeout).header("Content-Type", "application/json");
        b.POST(body == null ? HttpRequest.BodyPublishers.noBody()
                : HttpRequest.BodyPublishers.ofByteArray(MAPPER.writeValueAsBytes(body)));
        return send(b.build());
    }

    private HttpRequest.Builder request(String path, Duration timeout) {
        HttpRequest.Builder b = HttpRequest.newBuilder(server.resolve(path)).timeout(timeout)
                .header("Accept", "application/json").header("User-Agent", "studio-worker/" + WorkerMain.VERSION);
        if (authorization != null) {
            b.header("Authorization", authorization);
        }
        return b;
    }

    private Optional<Map<String, Object>> send(HttpRequest request) throws IOException, InterruptedException {
        HttpResponse<byte[]> response = http.send(request, HttpResponse.BodyHandlers.ofByteArray());
        if (response.statusCode() == 204) {
            return Optional.empty();
        }
        if (response.statusCode() >= 300) {
            throw new ApiError(response.statusCode(), new String(response.body(), StandardCharsets.UTF_8));
        }
        return Optional.of(MAPPER.readValue(response.body(), new TypeReference<Map<String, Object>>() { }));
    }

    static ObjectMapper mapper() {
        return MAPPER;
    }

    private static String abbreviate(String s) {
        return s.length() <= 500 ? s : s.substring(0, 500) + "…";
    }
}
