package com.studioautomation.platform.identity.internal;

import java.time.OffsetDateTime;
import java.util.Locale;
import java.util.Map;
import java.util.Optional;
import java.util.UUID;

import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.security.core.Authentication;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.security.oauth2.server.resource.authentication.JwtAuthenticationToken;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.TransactionDefinition;
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.web.context.request.RequestAttributes;
import org.springframework.web.context.request.RequestContextHolder;

import com.studioautomation.platform.identity.CurrentUser;
import com.studioautomation.platform.identity.CurrentUserProvider;
import com.studioautomation.platform.shared.audit.AuditPublisher;
import com.studioautomation.platform.shared.audit.AuditRecord;
import com.studioautomation.platform.shared.tenant.TenantContext;
import com.studioautomation.platform.shared.web.ApiException;

/**
 * Maps an access token to a provisioned platform user.
 *
 * <p>Access is by controlled provisioning only: a token is accepted if its issuer and subject are
 * already linked to a user, or if its <em>verified</em> email matches a provisioned user that has
 * not been linked yet (first sign-in). Anyone else is rejected, even with a valid token.
 */
@Service
class CurrentUserService implements CurrentUserProvider {

    private static final String CACHE_ATTRIBUTE = CurrentUserService.class.getName();

    private final JdbcClient jdbc;
    private final AuditPublisher audit;
    private final TransactionTemplate platformTransaction;

    CurrentUserService(JdbcClient jdbc, AuditPublisher audit, PlatformTransactionManager transactionManager) {
        this.jdbc = jdbc;
        this.audit = audit;
        this.platformTransaction = new TransactionTemplate(transactionManager);
        this.platformTransaction.setPropagationBehavior(TransactionDefinition.PROPAGATION_REQUIRES_NEW);
    }

    @Override
    public CurrentUser get() {
        RequestAttributes request = RequestContextHolder.getRequestAttributes();
        if (request != null && request.getAttribute(CACHE_ATTRIBUTE, RequestAttributes.SCOPE_REQUEST) instanceof CurrentUser cached) {
            return cached;
        }
        CurrentUser user = resolve(currentJwt());
        if (request != null) {
            request.setAttribute(CACHE_ATTRIBUTE, user, RequestAttributes.SCOPE_REQUEST);
        }
        return user;
    }

    private static Jwt currentJwt() {
        Authentication authentication = SecurityContextHolder.getContext().getAuthentication();
        if (authentication instanceof JwtAuthenticationToken token) {
            return token.getToken();
        }
        throw new ApiException(HttpStatus.UNAUTHORIZED, "unauthenticated", "Unauthenticated", "Authentication is required.");
    }

    private CurrentUser resolve(Jwt jwt) {
        // All user resolution happens at platform scope, independent of any tenant being accessed.
        return TenantContext.callAs(null, () -> platformTransaction.execute(status -> resolveInTransaction(jwt)));
    }

    private CurrentUser resolveInTransaction(Jwt jwt) {
        String issuer = jwt.getIssuer() == null ? "" : jwt.getIssuer().toString();
        String subject = jwt.getSubject();
        UserRow user = findLinked(issuer, subject).orElseGet(() -> linkOnFirstSignIn(jwt, issuer, subject));

        if ("DISABLED".equals(user.status())) {
            throw notAllowed("Your account is disabled.");
        }
        recordSignInIfNewSession(user, jwt.getClaimAsString("sid"));
        return new CurrentUser(user.id(), user.email(), user.displayName(), user.platformAdmin());
    }

    private Optional<UserRow> findLinked(String issuer, String subject) {
        return jdbc.sql("""
                        select id, email, display_name, status, platform_admin, last_session_id
                        from app_user where idp_issuer = :issuer and idp_subject = :subject""")
                .param("issuer", issuer).param("subject", subject)
                .query(UserRow.class).optional();
    }

    private UserRow linkOnFirstSignIn(Jwt jwt, String issuer, String subject) {
        String email = Optional.ofNullable(jwt.getClaimAsString("email")).map(e -> e.toLowerCase(Locale.ROOT)).orElse(null);
        boolean verified = Boolean.TRUE.equals(jwt.getClaimAsBoolean("email_verified"));
        if (email == null || !verified) {
            rejectSignIn(email, "Token has no verified email");
        }
        int linked = jdbc.sql("""
                        update app_user
                           set idp_issuer = :issuer, idp_subject = :subject,
                               status = case when status = 'PENDING' then 'ACTIVE' else status end,
                               updated_at = now(), version = version + 1
                         where email = :email and idp_subject is null""")
                .param("issuer", issuer).param("subject", subject).param("email", email)
                .update();
        if (linked == 0) {
            rejectSignIn(email, "No provisioned, unlinked user with this email");
        }
        UserRow user = findLinked(issuer, subject).orElseThrow();
        audit.recordPlatform(new AuditPublisher.Actor(user.id(), user.email()), "USER_IDENTITY_LINKED", "user", user.id(),
                Map.of("issuer", issuer));
        return user;
    }

    private void rejectSignIn(String email, String reason) {
        audit.recordIndependently(null, new AuditPublisher.Actor(null, email == null ? "unknown" : email),
                "SIGN_IN_REJECTED", "user", null, AuditRecord.Outcome.DENIED, Map.of("reason", reason));
        throw notAllowed("Your account has not been provisioned for STUDIO AUTOMATION. Ask an administrator for access.");
    }

    private void recordSignInIfNewSession(UserRow user, String sessionId) {
        if (sessionId == null) {
            return;
        }
        int updated = jdbc.sql("""
                        update app_user set last_session_id = :sid, last_sign_in_at = :now
                         where id = :id and last_session_id is distinct from :sid""")
                .param("sid", sessionId).param("now", OffsetDateTime.now()).param("id", user.id())
                .update();
        if (updated == 1) {
            audit.recordPlatform(new AuditPublisher.Actor(user.id(), user.email()), "USER_SIGNED_IN", "user", user.id(), Map.of());
        }
    }

    private static ApiException notAllowed(String detail) {
        return new ApiException(HttpStatus.FORBIDDEN, "not-provisioned", "Access not granted", detail);
    }

    record UserRow(UUID id, String email, String displayName, String status, boolean platformAdmin, String lastSessionId) {
    }
}
