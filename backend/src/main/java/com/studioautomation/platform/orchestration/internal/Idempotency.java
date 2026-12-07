package com.studioautomation.platform.orchestration.internal;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.HexFormat;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.TreeMap;
import java.util.UUID;

import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Component;
import org.springframework.transaction.annotation.Propagation;
import org.springframework.transaction.annotation.Transactional;

import com.studioautomation.platform.shared.tenant.TenantContext;
import com.studioautomation.platform.shared.web.ApiException;

/**
 * {@code Idempotency-Key} support for requests that create resources. The first request with a key
 * creates the resource; a repeat with the same key and the same body returns the same resource; a
 * repeat with a different body is rejected. Concurrent requests with one key are serialized with a
 * transaction-scoped advisory lock.
 */
@Component
class Idempotency {

    private final JdbcClient jdbc;
    private final Json json;

    Idempotency(JdbcClient jdbc, Json json) {
        this.jdbc = jdbc;
        this.json = json;
    }

    /** Locks the key for this transaction and returns the resource an earlier identical request created. */
    @Transactional(propagation = Propagation.MANDATORY)
    Optional<UUID> lookup(String scope, String key, String requestHash) {
        validate(key);
        UUID tenant = TenantContext.require();
        jdbc.sql("select pg_advisory_xact_lock(hashtextextended(:k, 0))")
                .param("k", tenant + "|" + scope + "|" + key).query().singleRow();
        return jdbc.sql("""
                        select request_hash, resource_id from idempotency_key
                         where tenant_id = :t and scope = :s and key = :k""")
                .param("t", tenant).param("s", scope).param("k", key)
                .query((rs, i) -> {
                    if (!rs.getString("request_hash").equals(requestHash)) {
                        throw new ApiException(HttpStatus.UNPROCESSABLE_CONTENT, "idempotency-key-reused",
                                "Idempotency key reused", "This Idempotency-Key was already used for a different request.");
                    }
                    return rs.getObject("resource_id", UUID.class);
                })
                .optional();
    }

    @Transactional(propagation = Propagation.MANDATORY)
    void remember(String scope, String key, String requestHash, UUID resourceId) {
        jdbc.sql("""
                        insert into idempotency_key (tenant_id, scope, key, request_hash, resource_id)
                        values (:t, :s, :k, :h, :r)""")
                .param("t", TenantContext.require()).param("s", scope).param("k", key).param("h", requestHash)
                .param("r", resourceId).update();
    }

    /** SHA-256 of the request with object keys sorted, so key order does not matter. */
    String hash(Object request) {
        try {
            byte[] digest = MessageDigest.getInstance("SHA-256")
                    .digest(json.write(sorted(request)).getBytes(StandardCharsets.UTF_8));
            return HexFormat.of().formatHex(digest);
        } catch (NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }

    private static Object sorted(Object value) {
        if (value instanceof Map<?, ?> map) {
            TreeMap<String, Object> out = new TreeMap<>();
            map.forEach((k, v) -> out.put(String.valueOf(k), sorted(v)));
            return out;
        }
        if (value instanceof List<?> list) {
            return list.stream().map(Idempotency::sorted).toList();
        }
        return value;
    }

    private static void validate(String key) {
        if (key.isBlank() || key.length() > 200) {
            throw ApiException.badRequest("Idempotency-Key must be 1 to 200 characters.");
        }
    }
}
