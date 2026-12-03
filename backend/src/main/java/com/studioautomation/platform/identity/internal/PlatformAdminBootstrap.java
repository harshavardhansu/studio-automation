package com.studioautomation.platform.identity.internal;

import java.util.Locale;
import java.util.Map;
import java.util.UUID;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.ApplicationArguments;
import org.springframework.boot.ApplicationRunner;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Component;
import org.springframework.transaction.annotation.Transactional;

import com.studioautomation.platform.shared.audit.AuditPublisher;

/**
 * Creates the first platform administrator on an empty installation.
 *
 * <p>If {@code studio.bootstrap.platform-admin-email} is set and no platform administrator exists,
 * a pending user with that email is provisioned. It becomes active when the person signs in through
 * the identity provider with that verified email. Does nothing once any platform administrator exists.
 */
@Component
class PlatformAdminBootstrap implements ApplicationRunner {

    private static final Logger log = LoggerFactory.getLogger(PlatformAdminBootstrap.class);

    private final JdbcClient jdbc;
    private final AuditPublisher audit;
    private final String email;

    PlatformAdminBootstrap(JdbcClient jdbc, AuditPublisher audit,
                           @Value("${studio.bootstrap.platform-admin-email:}") String email) {
        this.jdbc = jdbc;
        this.audit = audit;
        this.email = email.trim().toLowerCase(Locale.ROOT);
    }

    @Override
    @Transactional
    public void run(ApplicationArguments args) {
        if (email.isEmpty()) {
            return;
        }
        boolean adminExists = jdbc.sql("select exists (select 1 from app_user where platform_admin)").query(Boolean.class).single();
        if (adminExists) {
            return;
        }
        UUID id = jdbc.sql("""
                        insert into app_user (email, display_name, platform_admin) values (:email, :name, true)
                        on conflict (email) do update set platform_admin = true, updated_at = now(), version = app_user.version + 1
                        returning id""")
                .param("email", email).param("name", "Platform Administrator")
                .query(UUID.class).single();
        audit.recordPlatform(AuditPublisher.Actor.SYSTEM, "PLATFORM_ADMIN_BOOTSTRAPPED", "user", id, Map.of("email", email));
        log.info("Provisioned initial platform administrator {}", email);
    }
}
