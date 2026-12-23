-- Phase 5: SSH keys for the SFTP connector (ADR-0013). The key and user name stay in the secret store.

ALTER TABLE credential DROP CONSTRAINT credential_type_check;
ALTER TABLE credential ADD CONSTRAINT credential_type_check
    CHECK (type IN ('BEARER_TOKEN', 'API_KEY', 'BASIC', 'OAUTH2_SECRET', 'OAUTH2_CERTIFICATE', 'SSH_KEY'));
