-- Phase 5: OAuth2 client credentials (ADR-0012), with a client secret or a certificate. The token
-- address and scope are not secret; client id, secret and private key stay in the secret store.

ALTER TABLE credential DROP CONSTRAINT credential_type_check;
ALTER TABLE credential ADD CONSTRAINT credential_type_check
    CHECK (type IN ('BEARER_TOKEN', 'API_KEY', 'BASIC', 'OAUTH2_SECRET', 'OAUTH2_CERTIFICATE'));

ALTER TABLE credential ADD COLUMN token_url text CHECK (length(token_url) <= 1000);
ALTER TABLE credential ADD COLUMN scope text CHECK (length(scope) <= 1000);
ALTER TABLE credential ADD CONSTRAINT credential_oauth2_check
    CHECK ((type IN ('OAUTH2_SECRET', 'OAUTH2_CERTIFICATE')) = (token_url IS NOT NULL));
