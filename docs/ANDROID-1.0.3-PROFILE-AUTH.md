# Android 1.0.3 / versionCode 4

Formal package `com.flowon.moadoom` now retains the phase20 customer profile,
appearance settings and live resident-number read, alongside the existing account
login and same-account PC pairing from 1.0.2. The trial package is a separate
installation/update channel and is not silently replaced.

## Authentication and disclosure

- Every resident-number read opens a fresh Android authentication screen. The user
  can use strong biometrics or the device PIN/pattern/password; the account's
  credential-only preference is honored. A separate explicit credential button is
  also available when biometric preference is active.
- `ProfileAuthenticationActivity` is non-exported and owns its own BiometricPrompt,
  so sensitive-read callbacks cannot replace the login Activity's callbacks.
  Cancellation, process recreation and invalidated keys fail closed. Result IDs
  prevent an old result completing a different pending request.
- Android 11+: Android Keystore EC signing key with zero-duration per-operation
  biometric/device-credential authorization and a CryptoObject.
- Android 8-10: Android's credential API requires a timed key. The key is authorized
  for five seconds, while the application still requires a new successful OS prompt
  for every request before initializing/signing. This is not hardware per-operation
  credential enforcement on those older versions.
- The first read on a newly registered device requires a fresh single-use PC code
  to bind its public key. A code consumed by pairing cannot be reused for this step.
  No private key leaves Android Keystore.
- Enrollment HTTP 403 is now distinct from challenge/reveal 403. A later expired
  challenge no longer misleadingly requests a new PC registration code.
- The existing PC API binds a 60-second challenge to one device/customer and
  consumes it on reveal. ProfileReader checks the current connection before and
  after each request. The resident number is never written into sync/offline data.
- A secure dialog displays the returned number for up to 30 seconds and clears it
  on pause/background. Cancellation produces no number.
- Formal-app update settings open ONEstore and never load the trial APK feed.

Android API reference: https://developer.android.com/identity/sign-in/biometric-auth

## Verification

- 163 JVM tests, no failures or skips; release lint and signed release build passed.
- Android 10 and Android 15: 23 instrumentation checks each covering real system
  PIN authentication/cancellation, account isolation, login, customer profile,
  appearance, Room v4-v5 migration, QR scanner, disconnect and encrypted DB.
- Both versions: actual pinned-TLS same-account pairing, wrong-account rejection
  without consuming the code, two syncs and family deletion propagation.
- Both versions: actual system PIN -> Keystore signature -> PC enrollment/reveal,
  replay rejection and cancellation of a fresh second authentication.
- Android 15: actual BiometricPrompt with a synthetic emulator fingerprint ->
  cryptographic signature -> PC reveal/replay checks.
- Android 15: actual ResidentNumberAction UI, first registration, PIN reveal,
  30-second auto-hide, second-read cancellation without reveal, third-read fresh
  authentication and background hide. PC audit records exactly two successful reads.
- Test fixtures are synthetic and run in isolated QA emulators. No production
  customer records or physical user phone were used or modified by these tests.

The initial ActivityScenario child-result teardown issue was fixed by testing via
the real parent Activity result registry. The screenshot-based profile tests were
updated to assert the production secure-window flag rather than attempting OS
screenshots of a protected window. Test failures remain in the execution record.

## Release gate

The frozen 1.0.2 submission is unchanged. Upload and request review for 1.0.3, then
verify approval of versionCode 4 and its exact artifact. Approval of 1.0.2 is not
approval of this build. General PC/site rollout also requires final desktop UI
acceptance of PC 2.5.34 and public artifact read-back. Staging is not publication.

The existing public PC 2.5.29 ONEstore review installer retains account and
profile-read APIs and remains available for review; general rollout targets 2.5.34.
