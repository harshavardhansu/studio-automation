-- When somebody has decided, the reminders of all others count as read. This finds them.
CREATE INDEX notification_open_resource_idx ON notification (tenant_id, resource_id) WHERE read_at IS NULL;
