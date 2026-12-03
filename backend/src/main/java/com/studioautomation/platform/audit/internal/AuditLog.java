package com.studioautomation.platform.audit.internal;

import java.sql.ResultSet;
import java.sql.SQLException;
import java.time.Instant;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.time.temporal.ChronoUnit;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.UUID;

import org.springframework.context.event.EventListener;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Component;
import org.springframework.transaction.annotation.Propagation;
import org.springframework.transaction.annotation.Transactional;
import tools.jackson.databind.MapperFeature;
import tools.jackson.databind.SerializationFeature;
import tools.jackson.databind.json.JsonMapper;

import com.studioautomation.platform.shared.audit.AuditRecord;
import com.studioautomation.platform.shared.tenant.TenantContext;

/**
 * Append-only, hash-chained audit log.
 *
 * <p>Writes to one chain are serialized with a transaction-scoped advisory lock so that sequence
 * numbers and previous-hash links are never forked by concurrent writers.
 */
@Component
public class AuditLog {

    private static final JsonMapper CANONICAL_JSON = JsonMapper.builder()
            .enable(MapperFeature.SORT_PROPERTIES_ALPHABETICALLY)
            .enable(SerializationFeature.ORDER_MAP_ENTRIES_BY_KEYS)
            .build();

    private final JdbcClient jdbc;

    AuditLog(JdbcClient jdbc) {
        this.jdbc = jdbc;
    }

    @EventListener
    @Transactional(propagation = Propagation.MANDATORY)
    public void on(AuditRecord record) {
        if (!java.util.Objects.equals(record.tenantId(), TenantContext.current().orElse(null))) {
            throw new IllegalStateException("Audit record tenant does not match the active tenant context");
        }
        String chainKey = record.tenantId() == null ? "platform" : record.tenantId().toString();
        jdbc.sql("select pg_advisory_xact_lock(hashtextextended(:key, 0))").param("key", "audit:" + chainKey)
                .query((rs, n) -> 1).list();

        record Tail(long seq, String hash) {
        }
        Tail tail = jdbc.sql("select chain_seq, hash from audit_event where chain_key = :key order by chain_seq desc limit 1")
                .param("key", chainKey)
                .query((rs, n) -> new Tail(rs.getLong(1), rs.getString(2)))
                .optional()
                .orElse(new Tail(0, AuditHasher.GENESIS));

        UUID id = jdbc.sql("select uuidv7()").query(UUID.class).single();
        long seq = tail.seq() + 1;
        // PostgreSQL stores microseconds; truncate so the hashed value equals the stored value.
        Instant occurredAt = Instant.now().truncatedTo(ChronoUnit.MICROS);
        String details = CANONICAL_JSON.writeValueAsString(record.details());
        String outcome = record.outcome().name();
        String hash = AuditHasher.hash(id, chainKey, seq, occurredAt, record.actorUserId(), record.actorLabel(),
                record.action(), record.resourceType(), record.resourceId(), outcome, details, record.clientIp(), tail.hash());

        jdbc.sql("""
                        insert into audit_event (id, tenant_id, chain_key, chain_seq, occurred_at, actor_user_id, actor_label,
                            action, resource_type, resource_id, outcome, details, client_ip, prev_hash, hash)
                        values (:id, :tenantId, :chainKey, :seq, :occurredAt, :actorUserId, :actorLabel,
                            :action, :resourceType, :resourceId, :outcome, :details, :clientIp, :prevHash, :hash)""")
                .param("id", id)
                .param("tenantId", record.tenantId())
                .param("chainKey", chainKey)
                .param("seq", seq)
                .param("occurredAt", OffsetDateTime.ofInstant(occurredAt, ZoneOffset.UTC))
                .param("actorUserId", record.actorUserId())
                .param("actorLabel", record.actorLabel())
                .param("action", record.action())
                .param("resourceType", record.resourceType())
                .param("resourceId", record.resourceId())
                .param("outcome", outcome)
                .param("details", details)
                .param("clientIp", record.clientIp())
                .param("prevHash", tail.hash())
                .param("hash", hash)
                .update();
    }

    /** Re-computes the whole chain of the current scope and reports the first inconsistency, if any. */
    @Transactional(readOnly = true)
    public Verification verifyCurrentChain() {
        String chainKey = TenantContext.current().map(UUID::toString).orElse("platform");
        List<StoredEvent> events = jdbc.sql("select * from audit_event where chain_key = :key order by chain_seq")
                .param("key", chainKey)
                .query(AuditLog::mapStored)
                .list();
        String expectedPrev = AuditHasher.GENESIS;
        long expectedSeq = 1;
        for (StoredEvent e : events) {
            if (e.seq() != expectedSeq) {
                return new Verification(false, events.size(), e.seq(), "Sequence gap: expected " + expectedSeq);
            }
            if (!e.prevHash().equals(expectedPrev)) {
                return new Verification(false, events.size(), e.seq(), "Previous-hash link is broken");
            }
            String recomputed = AuditHasher.hash(e.id(), chainKey, e.seq(), e.occurredAt(), e.actorUserId(), e.actorLabel(),
                    e.action(), e.resourceType(), e.resourceId(), e.outcome(), e.details(), e.clientIp(), e.prevHash());
            if (!recomputed.equals(e.hash())) {
                return new Verification(false, events.size(), e.seq(), "Event content does not match its hash");
            }
            expectedPrev = e.hash();
            expectedSeq++;
        }
        return new Verification(true, events.size(), null, null);
    }

    @Transactional(readOnly = true)
    public Page search(Filter filter, int page, int size) {
        StringBuilder where = new StringBuilder("chain_key = :key");
        List<Object[]> params = new ArrayList<>();
        params.add(new Object[] {"key", TenantContext.current().map(UUID::toString).orElse("platform")});
        if (filter.action() != null) {
            where.append(" and action = :action");
            params.add(new Object[] {"action", filter.action()});
        }
        if (filter.resourceType() != null) {
            where.append(" and resource_type = :resourceType");
            params.add(new Object[] {"resourceType", filter.resourceType()});
        }
        if (filter.resourceId() != null) {
            where.append(" and resource_id = :resourceId");
            params.add(new Object[] {"resourceId", filter.resourceId()});
        }
        if (filter.actorUserId() != null) {
            where.append(" and actor_user_id = :actor");
            params.add(new Object[] {"actor", filter.actorUserId()});
        }
        if (filter.outcome() != null) {
            where.append(" and outcome = :outcome");
            params.add(new Object[] {"outcome", filter.outcome()});
        }
        if (filter.from() != null) {
            where.append(" and occurred_at >= :from");
            params.add(new Object[] {"from", OffsetDateTime.ofInstant(filter.from(), ZoneOffset.UTC)});
        }
        if (filter.to() != null) {
            where.append(" and occurred_at < :to");
            params.add(new Object[] {"to", OffsetDateTime.ofInstant(filter.to(), ZoneOffset.UTC)});
        }
        var count = jdbc.sql("select count(*) from audit_event where " + where);
        var select = jdbc.sql("select * from audit_event where " + where + " order by chain_seq desc limit :limit offset :offset")
                .param("limit", size).param("offset", (long) page * size);
        for (Object[] p : params) {
            count = count.param((String) p[0], p[1]);
            select = select.param((String) p[0], p[1]);
        }
        long total = count.query(Long.class).single();
        List<StoredEvent> items = select.query(AuditLog::mapStored).list();
        return new Page(items, total);
    }

    private static StoredEvent mapStored(ResultSet rs, int n) throws SQLException {
        return new StoredEvent(
                rs.getObject("id", UUID.class),
                rs.getLong("chain_seq"),
                rs.getObject("occurred_at", OffsetDateTime.class).toInstant(),
                rs.getObject("actor_user_id", UUID.class),
                rs.getString("actor_label"),
                rs.getString("action"),
                rs.getString("resource_type"),
                rs.getString("resource_id"),
                rs.getString("outcome"),
                rs.getString("details"),
                rs.getString("client_ip"),
                rs.getString("prev_hash"),
                rs.getString("hash"));
    }

    public record StoredEvent(UUID id, long seq, Instant occurredAt, UUID actorUserId, String actorLabel, String action,
                              String resourceType, String resourceId, String outcome, String details, String clientIp,
                              String prevHash, String hash) {

        public Map<String, Object> detailsAsMap() {
            return CANONICAL_JSON.readValue(details, Map.class);
        }
    }

    public record Filter(String action, String resourceType, String resourceId, UUID actorUserId, String outcome,
                         Instant from, Instant to) {
    }

    public record Page(List<StoredEvent> items, long total) {
    }

    public record Verification(boolean valid, int eventsChecked, Long firstInvalidSeq, String problem) {
    }
}
