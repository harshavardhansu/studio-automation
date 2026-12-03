package com.studioautomation.platform.shared.web;

import org.springframework.web.context.request.RequestContextHolder;
import org.springframework.web.context.request.ServletRequestAttributes;

/** Access to details of the current HTTP request, if there is one. */
public final class RequestInfo {

    private RequestInfo() {
    }

    /**
     * The client address as seen by the server. Behind a proxy this is only the real client when
     * forwarded headers are explicitly trusted ({@code server.forward-headers-strategy}).
     */
    public static String clientIp() {
        if (RequestContextHolder.getRequestAttributes() instanceof ServletRequestAttributes attributes) {
            return attributes.getRequest().getRemoteAddr();
        }
        return null;
    }
}
