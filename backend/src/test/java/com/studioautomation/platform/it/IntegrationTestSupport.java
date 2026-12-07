package com.studioautomation.platform.it;

import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.jwt;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.patch;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.put;

import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.SQLException;
import java.util.Map;
import java.util.UUID;

import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
import org.springframework.boot.test.context.TestConfiguration;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Import;
import org.springframework.context.annotation.Primary;
import org.springframework.http.MediaType;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.MvcResult;
import org.springframework.test.web.servlet.request.MockHttpServletRequestBuilder;
import org.springframework.test.web.servlet.request.RequestPostProcessor;
import org.testcontainers.junit.jupiter.Testcontainers;
import org.testcontainers.postgresql.PostgreSQLContainer;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.json.JsonMapper;

import com.studioautomation.platform.TestcontainersConfiguration;

/**
 * Base for end-to-end API tests: the full application against real PostgreSQL, called through
 * the HTTP layer with signed-in users simulated as validated OIDC tokens.
 */
// The engine loop is off: tests drive the engine with Engine.runDueTasks() and move TestClock.
@SpringBootTest(properties = {"studio.bootstrap.platform-admin-email=" + IntegrationTestSupport.PLATFORM_ADMIN,
        "studio.engine.enabled=false"})
@AutoConfigureMockMvc
@Import({TestcontainersConfiguration.class, IntegrationTestSupport.ClockConfiguration.class})
@Testcontainers(disabledWithoutDocker = true)
public abstract class IntegrationTestSupport {

    @TestConfiguration(proxyBeanMethods = false)
    static class ClockConfiguration {
        @Bean
        @Primary
        TestClock testClock() {
            return new TestClock();
        }
    }

    static final String ISSUER = "http://localhost:8180/realms/studio-automation";
    static final String PLATFORM_ADMIN = "platform.admin@test.local";

    @Autowired
    protected MockMvc mvc;

    @Autowired
    protected JsonMapper json;

    @Autowired
    protected PostgreSQLContainer postgres;

    /** A signed-in user with a verified email. The OIDC subject is derived from the email. */
    protected static RequestPostProcessor as(String email) {
        return as(email, true);
    }

    protected static RequestPostProcessor as(String email, boolean emailVerified) {
        return jwt().jwt(token -> token
                .issuer(ISSUER)
                .subject("sub-" + email)
                .claim("email", email)
                .claim("email_verified", emailVerified)
                .claim("sid", "session-" + email)
                .claim("aud", "studio-api"));
    }

    protected JsonNode getJson(String path, RequestPostProcessor user, int expectedStatus) throws Exception {
        return send(get(path), user, null, expectedStatus);
    }

    protected JsonNode postJson(String path, RequestPostProcessor user, Object body, int expectedStatus) throws Exception {
        return send(post(path), user, body, expectedStatus);
    }

    protected JsonNode patchJson(String path, RequestPostProcessor user, Object body, int expectedStatus) throws Exception {
        return send(patch(path), user, body, expectedStatus);
    }

    protected JsonNode putJson(String path, RequestPostProcessor user, Object body, int expectedStatus) throws Exception {
        return send(put(path), user, body, expectedStatus);
    }

    protected JsonNode send(MockHttpServletRequestBuilder request, RequestPostProcessor user, Object body,
                            int expectedStatus) throws Exception {
        request.with(user);
        if (body != null) {
            request.contentType(MediaType.APPLICATION_JSON).content(json.writeValueAsString(body));
        }
        MvcResult result = mvc.perform(request).andReturn();
        int status = result.getResponse().getStatus();
        String content = result.getResponse().getContentAsString();
        if (status != expectedStatus) {
            throw new AssertionError("Expected HTTP " + expectedStatus + " but got " + status + " for "
                    + result.getRequest().getMethod() + " " + result.getRequest().getRequestURI() + ": " + content);
        }
        return content.isEmpty() ? json.readTree("null") : json.readTree(content);
    }

    /** A fresh organization and tenant whose initial Tenant Administrator is {@code adminEmail}. */
    protected UUID newTenant(String adminEmail) throws Exception {
        String suffix = UUID.randomUUID().toString().substring(0, 8);
        JsonNode org = postJson("/api/v1/platform/organizations", as(PLATFORM_ADMIN),
                Map.of("name", "Org " + suffix, "slug", "org-" + suffix), 201);
        JsonNode tenant = postJson("/api/v1/platform/tenants", as(PLATFORM_ADMIN), Map.of(
                "organizationId", org.get("id").asString(), "name", "Tenant " + suffix, "slug", "tenant-" + suffix,
                "initialAdminEmail", adminEmail, "initialAdminDisplayName", "Admin " + suffix), 201);
        return UUID.fromString(tenant.get("id").asString());
    }

    protected static String unique(String prefix) {
        return prefix + "-" + UUID.randomUUID().toString().substring(0, 8) + "@test.local";
    }

    /** A connection as the database owner (superuser), bypassing row-level security. For assertions only. */
    protected Connection ownerConnection() throws SQLException {
        return DriverManager.getConnection(postgres.getJdbcUrl(), postgres.getUsername(), postgres.getPassword());
    }

    protected static String tenantPath(UUID tenantId, String suffix) {
        return "/api/v1/tenants/" + tenantId + suffix;
    }
}
