package com.studioautomation.platform.identity.internal;

import java.util.UUID;

import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import com.studioautomation.platform.identity.RoleDirectory;

@Service
class RoleDirectoryService implements RoleDirectory {

    private final JdbcClient jdbc;

    RoleDirectoryService(JdbcClient jdbc) {
        this.jdbc = jdbc;
    }

    /** Row-level security limits the lookup to the tenant's own roles and the shared system roles. */
    @Override
    @Transactional(readOnly = true)
    public boolean roleExists(UUID roleId) {
        return jdbc.sql("select exists (select 1 from role where id = :id)").param("id", roleId)
                .query(Boolean.class).single();
    }
}
