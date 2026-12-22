# Connecting Microsoft 365

For the Microsoft 365 administrator. The goal is an app that can use **one mailbox and one SharePoint site, and nothing else**. Use a test tenant or a test mailbox and site first: the connector has not been tested against the real service yet.

Commands follow Microsoft's documentation as of December 2026. Check them against the linked pages before running them.

## 1. Register the app (Microsoft Entra admin center)

1. **App registrations → New registration.** Single tenant, no redirect address.
2. Note the **Application (client) id** and the **Directory (tenant) id**.
3. **Certificates & secrets:** upload a certificate (preferred) or create a client secret. Note its expiry date.

## 2. Allow one mailbox (Exchange Online PowerShell)

Use *RBAC for Applications*. Do **not** also grant `Mail.*` application permissions in Entra: those would open every mailbox.

```powershell
New-ServicePrincipal -AppId <client id> -ObjectId <object id of the enterprise application> -DisplayName "Studio Automation"
New-ManagementScope -Name "Studio mailbox" -RecipientRestrictionFilter "PrimarySmtpAddress -eq 'robot@contoso.com'"
New-ManagementRoleAssignment -App <client id> -Role "Application Mail.Send" -CustomResourceScope "Studio mailbox"
New-ManagementRoleAssignment -App <client id> -Role "Application Mail.ReadWrite" -CustomResourceScope "Studio mailbox"
Test-ServicePrincipalAuthorization -Identity <client id> -Resource robot@contoso.com
```

Changes can take a while to apply. `Mail.ReadWrite` is needed to mark and move mail; leave it out if the robot only sends.

## 3. Allow one site

1. In Entra, add the Microsoft Graph **application** permission `Sites.Selected` and grant admin consent. By itself it opens no site. Do not add `Sites.*.All` or `Files.*.All`.
2. Grant the site to the app with an administrator's account, for example in Graph Explorer:

```http
POST https://graph.microsoft.com/v1.0/sites/<site id>/permissions
{"roles": ["write"], "grantedToIdentities": [{"application": {"id": "<client id>", "displayName": "Studio Automation"}}]}
```

Use `read` instead of `write` if the robot only reads files.

## 4. Enter it in STUDIO AUTOMATION

**Credentials → New credential**, entered by the administrator, so nobody else sees the secret:

| Field | Value |
|---|---|
| Type | OAuth2 app with a certificate, or with a client secret |
| Token address | `https://login.microsoftonline.com/<directory id>/oauth2/v2.0/token` |
| Scope | `https://graph.microsoft.com/.default` |
| Allowed hosts | `login.microsoftonline.com` and `graph.microsoft.com` |

**Connections → New connection → Microsoft 365**, with the mailbox and the site's address. Then press **Test**. Worker machines must be able to reach both hosts and `*.sharepoint.com`.

## 5. Checklist for the first real test

The connector counts as complete only when all of these have passed with a real tenant. Record the date and the results in the [progress report](../reports/phase-5-progress.md).

- [ ] The connection test names the inbox and the site.
- [ ] A connection to another mailbox is refused with *AccessDenied*. The same for another site.
- [ ] Send a mail with a text and a binary attachment. It arrives once and is in Sent Items.
- [ ] Find mail by sender, subject with special letters, date and unread state, in the inbox and in a subfolder.
- [ ] Mark a mail as read and move it. The id still works after the move.
- [ ] List a folder; write, read back and replace a file. Writing it again without *replace* fails with *AlreadyExists*.
- [ ] Sign in with a certificate and with a client secret.
- [ ] A wrong secret gives a clear message without the secret.

## Renewing

Before a secret or certificate expires, add a new one to the app, use **Replace value** on the Credentials page, test the connection, and then remove the old one from the app.

## Microsoft's documentation

- [Certificate credentials](https://learn.microsoft.com/en-us/entra/identity-platform/certificate-credentials) and [client credentials flow](https://learn.microsoft.com/en-us/entra/identity-platform/v2-oauth2-client-creds-grant-flow)
- [Microsoft Graph permissions](https://learn.microsoft.com/en-us/graph/permissions-reference)
- [Resource specific consent for SharePoint](https://learn.microsoft.com/en-us/sharepoint/dev/sp-add-ins-modernize/understanding-rsc-for-msgraph-and-sharepoint-online)
- [Throttling](https://learn.microsoft.com/en-us/graph/throttling)
