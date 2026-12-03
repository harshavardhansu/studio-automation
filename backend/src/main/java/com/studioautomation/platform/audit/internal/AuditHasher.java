package com.studioautomation.platform.audit.internal;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.time.Instant;
import java.util.HexFormat;
import java.util.UUID;

/**
 * Computes the chained SHA-256 hash of an audit event.
 *
 * <p>Each field is length-prefixed so that no two different events can produce the same input
 * (e.g. "ab"+"c" vs "a"+"bc").
 */
final class AuditHasher {

    static final String GENESIS = "0".repeat(64);

    private AuditHasher() {
    }

    static String hash(UUID id, String chainKey, long chainSeq, Instant occurredAt, UUID actorUserId, String actorLabel,
                       String action, String resourceType, String resourceId, String outcome, String details,
                       String clientIp, String prevHash) {
        StringBuilder input = new StringBuilder(256);
        for (String field : new String[] {
                id.toString(), chainKey, Long.toString(chainSeq), occurredAt.toString(),
                actorUserId == null ? "" : actorUserId.toString(), actorLabel, action, resourceType,
                resourceId == null ? "" : resourceId, outcome, details, clientIp == null ? "" : clientIp, prevHash}) {
            input.append(field.length()).append(':').append(field).append('|');
        }
        try {
            byte[] digest = MessageDigest.getInstance("SHA-256").digest(input.toString().getBytes(StandardCharsets.UTF_8));
            return HexFormat.of().formatHex(digest);
        } catch (NoSuchAlgorithmException e) {
            throw new IllegalStateException("SHA-256 is unavailable", e);
        }
    }
}
