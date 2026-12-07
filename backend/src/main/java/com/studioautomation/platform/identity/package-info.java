/**
 * Identity and access management: platform users and their link to the OIDC identity provider,
 * organizations and tenants, tenant membership, groups, roles, permissions and authorization.
 *
 * <p>Public API for other modules: {@link com.studioautomation.platform.identity.CurrentUserProvider},
 * {@link com.studioautomation.platform.identity.AccessControl}, {@link com.studioautomation.platform.identity.MemberDirectory},
 * {@link com.studioautomation.platform.identity.Permission}
 * and the published events.
 */
@ApplicationModule(displayName = "Identity and Access")
package com.studioautomation.platform.identity;

import org.springframework.modulith.ApplicationModule;
