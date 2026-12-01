# Billing runtime: test rollout, 2026-12-01

The Toss contract is complete, but all nine domestic card issuers were still under
review in the merchant dashboard. Live charging is intentionally closed.

## Deployed scope

- Additive migrations `20261201000000_billing_runtime.sql` and
  `20261201010000_billing_refund_operator.sql` and
  `20261201020000_billing_renewal_pause.sql` on project `fhdushntttxbfwkxylhz`.
- `moadoom-billing` Edge function; it verifies the user's JWT with Auth, requires
  email confirmation, checks the test-account allowlist, and binds the callback
  to a server-generated checkout/customer and a consent version.
- AES-GCM with random nonce and context binding for auth/billing/payment tokens.
  Encryption key and provider secret live in server secrets, never in Git/client.
- Fixed 5,990 KRW, taxable amount (`taxFreeAmount:0`), server-created order IDs.
- Durable jobs and the same Toss idempotency key on every retry. Unknown charges
  are queried by order before retry, with a 14-day limit before manual review.
- Monthly calendar anniversaries in Korea, including February and day 31.
- Cancellation serializes with job claim. Already-running work is reconciled and
  disclosed as pending; no new cycle starts after a prior cancellation commits.
- Verified refunds, operator review and amount confirmation, daily reconciliation
  of current-period payments, and key revocation after cancellation/deletion.
- Live paid access is combined with legacy entitlements without overwriting them.
  Test payments never grant real access. Owner roles and suspension are preserved.
- Account deletion unlinks the user, stops renewal, and queues key revocation.
  No PC/phone customer data, app signing key, or local installation is touched.
- Closed test records become eligible after 90 days; resolved live payment records
  after five years. Unresolved operations or unrevoked keys prevent cleanup.

## Current gates and verification

Public normal checkout is still review-only. The dedicated authenticated test
page is `/subscription/test.html`; `/subscription/pay.html` is a closed live
checkout. Explicit `expectedMode` prevents the test page ever charging live.

Server: `MOADOOM_PAY_MODE=test`, `MOADOOM_PAY_LIVE_APPROVED=false`.
DB: test enabled for one reviewer, test renewal disabled, live and live renewal
disabled. Public live config: `enabled:false`, no live client key.

The actual test MID returned by Toss is **tbill_gnasa3vnd**; the live/merchant MID
is **bill_gnasa3vnd**. Configure the exact observed MID, not a permissive prefix.

The merchant test API issued a synthetic-card billing key, approved 5,990 KRW,
accepted a full cancellation through the deployed authenticated Edge function,
and revoked the billing key. Repeated charge/refund jobs did not charge/refund
again. Live ledger stayed empty and the review account's entitlement unchanged.
This was server-to-server testing; it is not proof of a completed SDK UI callback
or a real card transaction. Final browser access failed with Windows permission
error `GetCursorPos / 0x80070005`; finish the full UI flow when access is restored.

Local tests: 13 runtime PostgreSQL scenarios, 13 existing billing-management
PostgreSQL tests, 9 runtime Node tests, 18 site billing JS tests and 17 site Python
tests. After the operator migration, relevant permission/paid/refund PostgreSQL
scenarios were rerun (3 passed). See local operational evidence, never credentials.

## Deployment and rollback

The existing hosted project uses direct SQL deployments, without migration
history. Do not run `db reset`, replay the initial CREATE migration, or deploy all
functions. Inspect existing objects first. Deploy only `moadoom-billing` using
`functions deploy moadoom-billing --use-api --no-verify-jwt`; the handler performs
authentication, and only `tick` accepts its separate worker token.

Five-minute `moadoom-billing-test-worker` cron invokes the function using a
dedicated token in Vault. It reconciles/revokes/cleans test records; it cannot
schedule monthly test renewals while `renewals_enabled=false`.

Emergency stop: disable both `enabled` and `renewals_enabled` for live; keep
reconciliation/refunds available. Do not drop ledgers, rotate encryption material
casually, or cancel already-known successful payments to resolve a network error.
Unknown operations require a provider order lookup and the original idempotency
key. Never create a new order to resolve an uncertain one.

Before live launch:

1. Verify usable domestic card issuers in Toss; do not equate contract completion
   with issuer approval.
2. Complete the SDK card registration/return flow with the allowlisted test user.
3. Review the production privacy/transaction retention disclosures and member
   notices (test-only disclosures are currently published). Test-only policy must
   not be silently used as a production collection notice.
4. Verify live client/secret pair for bill_gnasa3vnd and deploy live configuration.
   Preserve encryption key; finish all test revocations before changing modes.
5. Enable live DB configuration and the explicit server launch flag, then the
   public client flag. Review the 5,990 price, recurring consent, tax and refund
   terms before doing so. No automatic paid conversion of existing trials.
6. User performs one real card registration/payment; verify provider amount,
   member history, signed Windows/Android entitlement, cancellation and refund.
7. Verify renewal scheduling, failure notifications, cron monitoring and retention
   against production contracts before enabling live renewals. The current
   failure path stops repeat charging and shows past_due; dedicated failure mail
   notifications have not been enabled or verified.

Do not claim live launch, a real phone test, app-store approval, or automatic app
binary updates from this backend rollout.
