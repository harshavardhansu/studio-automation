package com.studioautomation.platform.identity.internal;

import java.util.Locale;
import java.util.UUID;

import org.springframework.jdbc.core.simple.JdbcClient;

/** Creates platform users by email (controlled provisioning). */
final class UserProvisioning {

    private UserProvisioning() {
    }

    /**
     * Returns the id of the user with this email, provisioning a PENDING user if none exists.
     * An existing user keeps its display name.
     */
    static UUID ensureUser(JdbcClient jdbc, String email, String displayName) {
        String normalized = email.trim().toLowerCase(Locale.ROOT);
        return jdbc.sql("""
                        with inserted as (
                            insert into app_user (email, display_name) values (:email, :name)
                            on conflict (email) do nothing
                            returning id)
                        select id from inserted
                        union all
                        select id from app_user where email = :email
                        limit 1""")
                .param("email", normalized).param("name", displayName.trim())
                .query(UUID.class).single();
    }
}
