# Mobile account binding — Windows 2.5.29 / Android 1.0.2

Android first signs into the existing central account. A successful system device authentication then opens encrypted local credentials and data. Strong biometrics are optional; the phone's existing PIN, pattern or password is supported. No app-specific pattern or password is transmitted to the PC.

Before pairing or recovery, Android checks `/v1/account/check` using pinned TLS. An older PC cannot consume a registration code. The new PC verifies the short-lived central access token at its fixed trusted Auth `/user` endpoint, checks the immutable account ID and confirmed email against its native verified account context, and atomically persists device/account ownership. Customer APIs reject legacy unbound credentials until `/v1/account/bind` succeeds. Existing recovery, revocation, account expiry and TLS pinning remain enforced.

The PC receives only a short-lived account proof, never a password or refresh token. The proof is neither logged nor stored. Central failures leave registration/recovery codes unused. Device ownership survives database reset/restore and is checked on every authenticated LAN request. A copied device database cannot authorize a different PC account.

Mobile account logout stops automatic transmission and retains encrypted data for the same account. A different account, or pre-account unowned data, requires explicit local-data cleanup before entering the app. Cleanup includes pending operations and connection credentials; PC originals are untouched. Interrupted cleanup stays blocked. Saved credentials are encrypted with AndroidKeyStore-backed keys and require system authentication.

Existing Android 1.0.1/trial phones need the account-login update; Windows 2.5.29 intentionally refuses unbound synchronization. Formal ONEstore and trial packages remain distinct. Final publication must include tested signed Windows and Android artifacts and revised reviewer instructions.

Verification in progress: 64 Python integration tests passed locally, including account mismatch, missing credentials/configuration, network failure, token restart/isolation, real loopback TLS, profile reads, family sync and reset/restore. Android account isolation/device UI checks and signed installed-PC acceptance are separate gates; local Python results do not constitute physical-phone Wi-Fi acceptance.
