package com.studioautomation.platform.identity;

/** Resolves the platform user behind the current request's access token. */
public interface CurrentUserProvider {

    /**
     * @return the current user
     * @throws com.studioautomation.platform.shared.web.ApiException (403) if the token belongs to
     *         no provisioned or an disabled user
     */
    CurrentUser get();
}
