package com.studioautomation.platform.workforce.internal;

import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.core.Ordered;
import org.springframework.core.annotation.Order;
import org.springframework.http.HttpStatus;
import org.springframework.security.config.annotation.web.builders.HttpSecurity;
import org.springframework.security.config.http.SessionCreationPolicy;
import org.springframework.security.web.SecurityFilterChain;
import org.springframework.security.web.access.intercept.AuthorizationFilter;
import org.springframework.security.web.authentication.HttpStatusEntryPoint;

/**
 * Security for the worker API (ADR-0007). Worker endpoints accept only worker credentials; user
 * tokens are not accepted here, and worker credentials are not accepted anywhere else.
 */
@Configuration(proxyBeanMethods = false)
class WorkerSecurityConfiguration {

    @Bean
    @Order(Ordered.HIGHEST_PRECEDENCE + 10)
    SecurityFilterChain workerSecurity(HttpSecurity http, WorkerService workers) throws Exception {
        http
                .securityMatcher("/api/v1/worker/**")
                .authorizeHttpRequests(auth -> auth
                        .requestMatchers("/api/v1/worker/register").permitAll()
                        .anyRequest().hasRole("WORKER"))
                .addFilterBefore(new WorkerAuthenticationFilter(workers), AuthorizationFilter.class)
                .exceptionHandling(e -> e.authenticationEntryPoint(new HttpStatusEntryPoint(HttpStatus.UNAUTHORIZED)))
                .sessionManagement(session -> session.sessionCreationPolicy(SessionCreationPolicy.STATELESS))
                .csrf(csrf -> csrf.disable());
        return http.build();
    }
}
