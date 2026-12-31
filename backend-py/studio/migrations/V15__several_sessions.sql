-- Somebody can be signed in on several devices at once. While only the last session was remembered, nearly every request
-- from two devices looked like another sign-in, and the audit history filled with sign-ins that never happened.
-- last_session_id stays: during an update, servers of the version before still use it.
ALTER TABLE app_user ADD COLUMN session_ids text[] NOT NULL DEFAULT '{}';
UPDATE app_user SET session_ids = ARRAY[last_session_id] WHERE last_session_id IS NOT NULL;
