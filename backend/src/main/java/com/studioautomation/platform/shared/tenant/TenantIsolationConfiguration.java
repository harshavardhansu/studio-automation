package com.studioautomation.platform.shared.tenant;

import javax.sql.DataSource;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.config.BeanPostProcessor;
import org.springframework.boot.ApplicationRunner;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.jdbc.core.simple.JdbcClient;

/**
 * Wires tenant isolation into data access and refuses to start if it would be ineffective.
 */
@Configuration(proxyBeanMethods = false)
public class TenantIsolationConfiguration {

    private static final Logger log = LoggerFactory.getLogger(TenantIsolationConfiguration.class);

    @Bean
    static BeanPostProcessor tenantAwareDataSourcePostProcessor() {
        return new BeanPostProcessor() {
            @Override
            public Object postProcessAfterInitialization(Object bean, String beanName) {
                if (bean instanceof DataSource dataSource && !(bean instanceof TenantAwareDataSource)) {
                    return new TenantAwareDataSource(dataSource);
                }
                return bean;
            }
        };
    }

    /**
     * PostgreSQL superusers and roles with BYPASSRLS ignore row-level security entirely, which
     * would silently disable tenant isolation. The application must connect as a restricted role.
     */
    @Bean
    ApplicationRunner verifyRuntimeDatabaseRole(JdbcClient jdbc) {
        return args -> {
            var role = jdbc.sql("""
                            select current_user as name, rolsuper as superuser, rolbypassrls as bypass_rls
                            from pg_roles where rolname = current_user""")
                    .query((rs, n) -> new DatabaseRole(rs.getString("name"), rs.getBoolean("superuser"),
                            rs.getBoolean("bypass_rls")))
                    .single();
            if (role.superuser() || role.bypassRls()) {
                throw new IllegalStateException("Database user '" + role.name()
                        + "' bypasses row-level security. Configure STUDIO_DB_APP_USERNAME to a restricted "
                        + "role that is a member of studio_app.");
            }
            log.info("Tenant isolation active: application database role '{}' is subject to row-level security", role.name());
        };
    }

    record DatabaseRole(String name, boolean superuser, boolean bypassRls) {
    }
}
