# Android account login and single-PC binding

Status: implemented and verified; ONEstore 1.0.2 uploaded on 2026-12-03 at 12:43:34 KST and review requested at 12:49:08 KST. Visible status: 검증중. Approval and manual release are pending.

## Product behavior

- First use signs in to the existing Moadoom account, then authenticates with strong biometrics or the phone's PIN/pattern/password. Biometrics are optional.
- Stored account sessions are encrypted with AndroidKeyStore. Previously verified, unexpired sessions permit offline local access; new pairing/recovery requires online central verification.
- PC 2.5.29 validates the mobile access token against its fixed central Auth service and compares immutable issuer/subject. It refuses account mismatches before consuming a pairing code and persists account-bound device authorization.
- Account passwords and refresh tokens are never sent to the PC. Redirects are disabled on authentication traffic; LAN transport remains certificate-pinned TLS.
- One phone connects to one PC at a time. PC disconnect and account logout are separate. Logout stops automatic transfer. Another account or legacy unowned data requires explicit phone-data cleanup; PC originals remain intact.
- Account transitions and sync share a gate. Worker generations prevent stale failures from updating another account's state.
- Account-owned navigation ViewModels are isolated from the Activity's BiometricViewModel. Clearing the Activity store broke Android 15 cancellation callbacks; final code clears only the account-owned store on disposal.

## Verified final candidate

- Package com.flowon.moadoom, versionName 1.0.2, versionCode 3, min SDK 26, target SDK 35.
- APK SHA-256: 1a6e705297ca7ee57a3dbd194ea0bcdce40b8b909d226c72fc356972792e9b17.
- Existing release certificate SHA-256: c8e12a79f587284fe2571363dd07344fc4fb50bb9e11a507f7468c69c3cdf28a.
- Unit tests: 161 passed; release lint and signed build passed.
- Android 10 and 15: 18 distinct device checks each (pre-login DB guard 1, account isolation 7, real system PIN cancellation/retry/Keystore 1, existing login/QR/disconnect/database checks 8, pinned-TLS mismatch/correct-account/two-sync test 1).
- Android 15 bitmap QR decode failed once with a time-generated fixture; the unchanged 8-test batch passed on retry. Keep this test flake visible in the verification record.
- PC: related integration tests 64, release contracts/publisher tests 156, complete Windows CI 47020434444 passed at b6e5219c1efcc614f9366254776696d042aa446c.
- PC EXE/MSI signatures match the existing updater key; SHA-256 matches GitHub assets. MSI administrative extraction and isolated packaged startup/HTTPS health passed. User completed real central login in the isolated PC; UI showed 2.5.29 and Local Engine ok. QA profile intentionally does not change the real firewall.

## Rollout and limits

- PC 2.5.29 is a public prerelease for store review: https://github.com/nasawon0-beep/insurance-ai/releases/tag/v2.5.29-windows
- General PC update metadata and GitHub latest remain 2.5.28, because the old trial Android app has no account login. Change general rollout only when the matching formal app is approved.
- Website privacy notice updated at insurance-ai-updates commit fa17d3e6ebe0b4469ceec62b925119d93960cefa and verified live.
- Device automation uses synthetic central responses and synthetic customers; actual system credentials, Keystore and pinned TLS are exercised. Physical-phone/Wi-Fi end-to-end and production-data update installation were not performed.
- Original biometric-only checkpoint 9f42bba73cd7c3f2f2c73126a4721db2c2ca18c3 is superseded; do not upload its old APK.
- ONEstore upload and resubmission completed after the user resumed browser work. Review instructions PDF attached and product login/connection description updated. Review history: https://dev.onestore.net/dev/apps/product/0001013779/android/verification-history . Deployment is manual after approval; general PC auto-update remains held.

