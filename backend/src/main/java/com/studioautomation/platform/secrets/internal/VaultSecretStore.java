package com.studioautomation.platform.secrets.internal;

import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.regex.Pattern;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.json.JsonMapper;

import com.studioautomation.platform.shared.web.ApiException;

/**
 * HashiCorp Vault, KV version 2 (ADR-0008). Logs in with AppRole and keeps the token until shortly
 * before it expires, or until Vault refuses it. Values are never logged.
 */
@Component
class VaultSecretStore implements SecretStore {

    private static final Logger log = LoggerFactory.getLogger(VaultSecretStore.class);
    static final Pattern PATH = Pattern.compile("^tenants/[0-9a-f-]{36}/credentials/[0-9a-f-]{36}$");
    private static final Duration RENEW_BEFORE = Duration.ofMinutes(5);

    private final String address;
    private final String mount;
    private final String roleId;
    private final String secretId;
    private final Duration timeout;
    private final JsonMapper mapper;
    private final Clock clock;
    private final HttpClient http;

    private String token;
    private Instant tokenExpiresAt = Instant.MIN;

    VaultSecretStore(@Value("${studio.secrets.vault.address:}") String address,
                     @Value("${studio.secrets.vault.mount:studio}") String mount,
                     @Value("${studio.secrets.vault.role-id:studio-platform}") String roleId,
                     @Value("${studio.secrets.vault.secret-id:}") String secretId,
                     @Value("${studio.secrets.vault.timeout:5s}") Duration timeout,
                     JsonMapper mapper, Clock clock) {
        this.address = address == null ? "" : address.strip().replaceAll("/+$", "");
        this.mount = mount;
        this.roleId = roleId;
        this.secretId = secretId == null ? "" : secretId.strip();
        this.timeout = timeout;
        this.mapper = mapper;
        this.clock = clock;
        this.http = HttpClient.newBuilder().connectTimeout(timeout).followRedirects(HttpClient.Redirect.NEVER).build();
        if (configured()) {
            log.info("Credential values are stored in Vault at {} (mount '{}')", this.address, mount);
        } else {
            log.warn("No secret store is configured (studio.secrets.vault.address and secret-id): credentials cannot "
                    + "be created or used");
        }
    }

    @Override
    public boolean configured() {
        return !address.isEmpty() && !secretId.isEmpty();
    }

    @Override
    public int write(String path, Map<String, String> values) {
        JsonNode body = call("POST", "/v1/" + mount + "/data/" + checked(path), Map.of("data", values));
        return body.path("data").path("version").asInt();
    }

    @Override
    public Map<String, String> read(String path, int version) {
        JsonNode body = call("GET", "/v1/" + mount + "/data/" + checked(path) + "?version=" + version, null);
        JsonNode data = body.path("data").path("data");
        if (!data.isObject()) {
            throw unavailable("Version " + version + " of the credential value no longer exists in the secret store.");
        }
        Map<String, String> values = new LinkedHashMap<>();
        data.properties().forEach(e -> values.put(e.getKey(), e.getValue().asString()));
        return values;
    }

    @Override
    public void delete(String path) {
        call("DELETE", "/v1/" + mount + "/metadata/" + checked(path), null);
    }

    private static String checked(String path) {
        if (!PATH.matcher(path).matches()) {
            throw new IllegalArgumentException("Not a credential path: " + path);
        }
        return path;
    }

    private synchronized String token(boolean forceLogin) {
        if (!forceLogin && token != null && clock.instant().isBefore(tokenExpiresAt.minus(RENEW_BEFORE))) {
            return token;
        }
        HttpResponse<String> response = send("POST", "/v1/auth/approle/login", null,
                Map.of("role_id", roleId, "secret_id", secretId));
        if (response.statusCode() != 200) {
            token = null;
            log.error("Vault refused the platform's AppRole login (HTTP {})", response.statusCode());
            throw unavailable("The secret store refused the platform's login. Check the Vault AppRole settings.");
        }
        JsonNode auth = mapper.readTree(response.body()).path("auth");
        token = auth.path("client_token").asString();
        tokenExpiresAt = clock.instant().plusSeconds(Math.max(60, auth.path("lease_duration").asLong()));
        return token;
    }

    private JsonNode call(String method, String path, Object body) {
        if (!configured()) {
            throw new ApiException(HttpStatus.SERVICE_UNAVAILABLE, "secret-store-not-configured",
                    "Secret store not configured", "No secret store is configured, so credentials cannot be "
                    + "created or used. Configure HashiCorp Vault (see ADR-0008).");
        }
        HttpResponse<String> response = send(method, path, token(false), body);
        if (response.statusCode() == 403) {
            response = send(method, path, token(true), body);
        }
        int status = response.statusCode();
        if (status == 204 || status >= 200 && status < 300 && response.body().isBlank()) {
            return mapper.createObjectNode();
        }
        if (status >= 200 && status < 300) {
            return mapper.readTree(response.body());
        }
        if (status == 404) {
            throw unavailable("The credential value was not found in the secret store.");
        }
        log.error("Vault answered {} {} with HTTP {}", method, path.replaceAll("\\?.*", ""), status);
        throw unavailable("The secret store answered with HTTP " + status + ".");
    }

    private HttpResponse<String> send(String method, String path, String vaultToken, Object body) {
        HttpRequest.Builder request = HttpRequest.newBuilder(URI.create(address + path)).timeout(timeout)
                .header("Accept", "application/json");
        if (vaultToken != null) {
            request.header("X-Vault-Token", vaultToken);
        }
        request.method(method, body == null ? HttpRequest.BodyPublishers.noBody()
                : HttpRequest.BodyPublishers.ofString(mapper.writeValueAsString(body)));
        try {
            return http.send(request.build(), HttpResponse.BodyHandlers.ofString());
        } catch (IOException e) {
            log.error("Vault at {} is unreachable: {}", address, e.toString());
            throw unavailable("The secret store is unreachable.");
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw unavailable("Interrupted while calling the secret store.");
        }
    }

    private static ApiException unavailable(String detail) {
        return new ApiException(HttpStatus.SERVICE_UNAVAILABLE, "secret-store-unavailable", "Secret store unavailable",
                detail);
    }
}
