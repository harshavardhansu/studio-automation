package com.studioautomation.platform.shared.web;

import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.jwt;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.content;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import jakarta.validation.Valid;
import jakarta.validation.constraints.NotBlank;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.webmvc.test.autoconfigure.WebMvcTest;
import org.springframework.context.annotation.Import;
import org.springframework.http.MediaType;
import org.springframework.security.oauth2.jwt.JwtDecoder;
import org.springframework.test.context.bean.override.mockito.MockitoBean;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RestController;

import com.studioautomation.platform.shared.security.SecurityConfiguration;

/**
 * Verifies the platform-wide API conventions: authentication is required by default and
 * errors are returned as RFC 9457 Problem Details without leaking internals.
 */
@WebMvcTest(controllers = ApiConventionsTests.ProbeController.class, useDefaultFilters = false)
@Import({SecurityConfiguration.class, ApiExceptionHandler.class, ApiConventionsTests.ProbeController.class})
class ApiConventionsTests {

    @Autowired
    MockMvc mvc;

    @MockitoBean
    JwtDecoder jwtDecoder;

    @Test
    void unauthenticatedRequestIsRejected() throws Exception {
        mvc.perform(get("/probe/ok")).andExpect(status().isUnauthorized());
    }

    @Test
    void authenticatedRequestIsServed() throws Exception {
        mvc.perform(get("/probe/ok").with(jwt())).andExpect(status().isOk());
    }

    @Test
    void unexpectedErrorReturnsProblemWithErrorIdAndNoInternalDetails() throws Exception {
        mvc.perform(get("/probe/boom").with(jwt()))
                .andExpect(status().isInternalServerError())
                .andExpect(content().contentTypeCompatibleWith(MediaType.APPLICATION_PROBLEM_JSON))
                .andExpect(jsonPath("$.type").value("urn:studio-automation:problem:internal"))
                .andExpect(jsonPath("$.errorId").isNotEmpty())
                .andExpect(content().string(org.hamcrest.Matchers.not(
                        org.hamcrest.Matchers.containsString("secret-internal-detail"))));
    }

    @Test
    void validationErrorReturnsFieldErrors() throws Exception {
        mvc.perform(post("/probe/validate").with(jwt())
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"name\":\"\"}"))
                .andExpect(status().isBadRequest())
                .andExpect(content().contentTypeCompatibleWith(MediaType.APPLICATION_PROBLEM_JSON))
                .andExpect(jsonPath("$.type").value("urn:studio-automation:problem:validation"))
                .andExpect(jsonPath("$.errors[0].field").value("name"));
    }

    record ProbeRequest(@NotBlank String name) {
    }

    @RestController
    static class ProbeController {

        @GetMapping("/probe/ok")
        String ok() {
            return "ok";
        }

        @GetMapping("/probe/boom")
        String boom() {
            throw new IllegalStateException("secret-internal-detail");
        }

        @PostMapping("/probe/validate")
        String validate(@Valid @RequestBody ProbeRequest request) {
            return request.name();
        }
    }
}
