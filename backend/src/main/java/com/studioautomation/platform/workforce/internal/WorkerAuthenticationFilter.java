package com.studioautomation.platform.workforce.internal;

import java.io.IOException;
import java.util.List;
import java.util.Optional;

import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;

import org.springframework.security.authentication.AbstractAuthenticationToken;
import org.springframework.security.core.authority.SimpleGrantedAuthority;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.web.filter.OncePerRequestFilter;

import com.studioautomation.platform.shared.tenant.TenantContext;
import com.studioautomation.platform.workforce.WorkerPrincipal;

/**
 * Authenticates worker requests ({@code /api/v1/worker/**}) and binds the worker's tenant for the
 * request, so row-level security applies to everything the request touches. Not a bean, so it is
 * only part of the worker security chain.
 */
final class WorkerAuthenticationFilter extends OncePerRequestFilter {

    private final WorkerService workers;

    WorkerAuthenticationFilter(WorkerService workers) {
        this.workers = workers;
    }

    @Override
    protected void doFilterInternal(HttpServletRequest request, HttpServletResponse response, FilterChain chain)
            throws ServletException, IOException {
        Optional<WorkerPrincipal> principal = workers.authenticate(request.getHeader("Authorization"));
        if (principal.isEmpty()) {
            chain.doFilter(request, response);
            return;
        }
        WorkerPrincipal worker = principal.get();
        SecurityContextHolder.getContext().setAuthentication(new WorkerAuthentication(worker));
        TenantContext.set(worker.tenantId());
        try {
            chain.doFilter(request, response);
        } finally {
            TenantContext.clear();
            SecurityContextHolder.clearContext();
        }
    }

    static final class WorkerAuthentication extends AbstractAuthenticationToken {

        private final WorkerPrincipal worker;

        WorkerAuthentication(WorkerPrincipal worker) {
            super(List.of(new SimpleGrantedAuthority("ROLE_WORKER")));
            this.worker = worker;
            setAuthenticated(true);
        }

        @Override
        public Object getCredentials() {
            return "";
        }

        @Override
        public Object getPrincipal() {
            return worker;
        }
    }
}
