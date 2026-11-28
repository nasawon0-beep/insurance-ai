# Billing management rollout, 2026-11-29

This additive migration provides authenticated member billing history, renewal
cancellation requests, refund request receipt, and an owner/admin read-only queue.
It does not charge money, grant paid entitlements, refund money, or schedule jobs.
`payments_enabled` is hard-disabled and the website checkout remains in preview.

The hosted project previously used direct SQL deployments and has no
`supabase_migrations.schema_migrations` table. Apply this file once with the
authenticated CLI `db query --file ... --remote=fhdushntttxbfwkxylhz --yes`.
Do not blindly replay this migration or use `db reset` on production. Inspect
`billing_preflight_readonly.sql` first. Local tests use disposable databases only.

`billing_verify_rollback.sql` exercises live SQL permissions/functions with
synthetic auth/payment records inside one rolled-back transaction. It never
calls Toss, sends email, or changes a real member. The final read proves no test
records persisted and compares existing entitlement/cleanup fingerprints.

Account deletion cascades the billing account and unlinks user IDs from minimal
payment/refund/event records. No card number, billing key, payment key, email,
name, or free-text refund reason is stored in those tables. Retention periods,
privacy disclosures and cleanup jobs must be finalized before accepting paid
transactions; do not promise that every statutory transaction record is erased.

Before paid launch: complete Toss contract/review, encrypted provider credentials,
verified server-side PG writer, idempotent charge reconciliation, entitlement
bridge, cancellation-aware renewal worker, verified PG refunds, retention jobs,
operational monitoring, member notification and end-to-end production review.
Future renewal workers must lock/check the cancellation flag before charging.
Never treat a refund request as a completed provider refund.
