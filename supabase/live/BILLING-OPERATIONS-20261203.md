# Billing readiness and operating procedure — 2026-12-03

## Verified and deployed before launch

The public merchant test page completed the real Toss SDK flow: synthetic card
registration, sandbox identity verification, authKey callback, 5,990 KRW test
approval, cancellation of future renewal, and full refund. No real card was used.
The earlier December 1 API test and this December 3 browser test are distinct;
both payments were refunded and their billing keys revoked. Test renewals are off.

The checkout now distinguishes SDK cancellation, completed approval, definite
failure and uncertain processing. The server's `can_begin` blocks duplicate
checkout while a subscription, a billing key or unresolved operation exists.
After failed renewal, the ordinary member page displays a failure notice from the
runtime status even if the previous entitlement period has ended.

Migration `20261203000000_billing_operational_readiness.sql` adds an aggregate
owner/admin health RPC and service-only heartbeat. A successful cron SQL statement
alone is NOT proof of a working Edge function: use the recent `completed_at`
written only after the full worker run. No provider/encryption/worker secret or
authentication boundary was changed. `moadoom-billing` continues to authenticate
member JWTs against Auth and the worker using a separate token.

## Daily operations

1. Sign in as owner/admin, open `/admin/`, refresh the billing panel. Confirm the
   active mode has a worker completion within 15 minutes and attention count 0.
   Live being locked and not running is expected before launch.
2. Inspect pending refund requests. Read the order, amount, prior refund and
   member request before approving a refund; the interface requires the precise
   amount and final confirmation. A request receipt is not a completed refund.
3. For a stale worker, check the five-minute cron, Edge function errors and hosted
   availability. Do not generate a replacement order to fix an unknown outcome.
4. For uncertain payments, look up the SAME order in Toss and compare merchant,
   amount, currency, status and balance. Preserve the original job/idempotency key.
   After 14 days the engine requires manual reconciliation. Never guess success.
5. A definite decline stops automatic retries. The member sees a failure notice;
   clarify the card issue before asking them to register again. Keep existing
   paid periods and separately granted entitlements intact.

Monitoring is on demand in the operator screen. No separate failure-alert email
or SMS has been enabled; do not promise automatic alerts. During launch, check
the operator panel regularly. Toss sends its own approval/cancellation receipts.

## Privacy and retention

The public notice dated 2026-12-03 distinguishes current sandbox processing from
future paid service processing, identifies Toss, discloses checkout consent and
transaction identifiers, and explains account deletion with separated statutory
records. Raw card numbers/passwords/identity form values remain in Toss's form.
Test cleanup is 90 days after resolved closure. The existing runtime cleanup keeps
closed live contract/payment records for five years and holds unresolved work.
Non-payment complaint correspondence is handled separately under the published
three-year rule; the operator must remove it when that retention expires.

Sources checked: [record retention, Article 6](https://www.law.go.kr/lsLinkCommonInfo.do?lsJoLnkSeq=1018638379),
[Toss SDK billing guide](https://docs.tosspayments.com/guides/v2/billing/integration),
[Toss privacy policy](https://pages.tosspayments.com/terms/homepage/privacy/policy/).

## Remaining launch gate

- Verify usable issuer approval in the actual merchant dashboard. Contract
  completion alone is insufficient. No new issuer approval email was found on
  December 3 before this work.
- Verify the live key pair for `bill_gnasa3vnd`; never publish a secret. Preserve
  existing encryption material. Test-only page always sends `expectedMode:test`.
- Stage server, DB and public settings in order. Ordinary customers remain
  blocked until controlled real-card approval/refund and app entitlement checks
  have passed. The real card entry requires the owner; it has not happened here.
- Inspect one live renewal and failure scenario under controlled launch before
  enabling unrestricted automatic renewals. Nothing in this test turns trials
  into paid contracts.
- In an incident, set `enabled=false` and `renewals_enabled=false` for live in
  `moadoom_pay_config`; retain reconciliation, cancellation and refund capability.
  Do not use the server launch flag as an emergency switch after live operation,
  because that flag disables the entire handler including reconciliation.

Windows/Android binaries, signing keys, customer data, and download metadata were
not changed by this readiness update.
