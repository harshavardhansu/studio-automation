# Database design

PostgreSQL 18. The schema is made only by the files in `backend-py/studio/migrations`, in order. A file that was applied never changes. Why it is built this way: [ADR-0004](../adr/0004-data-access-and-tenant-isolation.md).

## Rules

1. Every row that belongs to a tenant has `tenant_id`, and **row-level security** compares it with the tenant of the transaction.
2. Foreign keys inside a tenant contain `tenant_id`, so a row cannot point to another tenant.
3. The server signs in as `studio_app_user`, which owns nothing and cannot go around rule 1. Only the migration job knows the owner.
4. Ids are UUIDs of version 7: unique everywhere, and in the order of time.
5. Times are `timestamptz`. JSON is used for content that only the program reads (definitions, inputs, results).
6. Values of credentials are never here, only their place in Vault.
7. A change must let the version before go on ([update](../operations/deployment.md#update)).

## The core

```mermaid
erDiagram
  organization ||--o{ tenant : has
  tenant ||--o{ workspace : has
  workspace ||--o{ project : has
  project ||--o{ automation : has
  automation ||--o{ automation_version : publishes
  automation ||--o| workflow_draft : "is edited in"
  automation_version ||--o{ execution : "runs as"
  execution ||--o{ execution_step : records
  execution ||--o{ execution_wait : "waits for"
  execution_wait ||--o| worker_task : "is done by"
  worker ||--o{ worker_task : takes
  worker_task ||--o{ execution_evidence : leaves
  work_queue ||--o{ work_item : holds
  work_item ||--o{ execution : causes
  automation_trigger ||--o{ execution : starts
```

## Tables by module

| Module | Tables |
|---|---|
| Identity | `organization`, `tenant`, `app_user`, `tenant_membership`, `user_group`, `group_member`, `role`, `permission`, `role_permission`, `role_assignment`, `access_review`, `access_review_item` |
| Audit | `audit_event` (a chain of checksums), `audit_checkpoint` (how far the background check is) |
| Control center | `workspace`, `project`, `automation`, `automation_version`, `workflow_draft`, `environment`, `execution_policy`, `release`, `release_decision` |
| Configuration, notifications | `configuration_entry`, `notification` |
| Credentials | `credential` |
| Workers | `worker`, `worker_credential` (hashes only), `worker_event`, `worker_usage` |
| Connections | `connection`, `connection_check`, `connection_rest`, `model_usage` |
| Documents | `document_type`, `document` (with the file), `document_reading` |
| Orchestration | `execution`, `execution_transition`, `execution_step`, `execution_log`, `execution_wait`, `worker_task`, `execution_evidence` (with the picture or log), `automation_trigger`, `trigger_event`, `work_queue`, `work_item`, `work_item_event`, `idempotency_key`, `engine_task` (the durable queue of the engine), `engine_node` |
| Assistants | `assistant_request` |
| Migration | `migration_project`, `migration_source`, `migration_bot`, `migration_case`, `migration_run`, `migration_batch`, `migration_event` |
| Operations | `alert_rule`, `alert`, `service_level`, `retention_policy`, `retention_run` |
| Insights | `cost_rates`, `business_case` |
| Packages | `package`, `package_installation`, `package_item`, `trusted_publisher`, `signing_key` (public part) |
| Schema | `flyway_schema_history` |

## What cannot be changed

Triggers and missing rights guard this, also against mistakes in the program:

- `audit_event`: no change, no deletion, no emptying.
- `automation_version`: a published definition stays as it is.
- `execution_evidence`: no change. Deleting only through functions that never touch the last 30 days or executions on hold.

## Tables without row-level security

| Table | Why |
|---|---|
| `tenant_membership` | read before a tenant is chosen: "which tenants am I in?" |
| `engine_task` | the engine takes the most urgent work of all tenants, then works inside the tenant of each task |
| `worker_credential` | a worker is recognized before its tenant is known |

`organization`, `tenant`, `app_user`, `permission` and `engine_node` belong to no tenant.

## How it grows

| Table | One execution adds about |
|---|---|
| `execution_step` | one row per activity that ran; loops add one per round and activity |
| `execution_transition` | 5 rows |
| `audit_event` | 2 rows, which are kept for ever |
| `execution_evidence` | one picture (about 100 kB) and one log per browser task |

Evidence is by far the largest part. The rules under **Governance > Retention** decide how long it stays; without a rule it stays for ever.
