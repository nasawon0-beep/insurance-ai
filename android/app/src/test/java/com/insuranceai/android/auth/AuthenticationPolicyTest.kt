package com.insuranceai.android.auth

import org.junit.Assert.*
import org.junit.Test

class AuthenticationPolicyTest {
    private val enrolled = AuthenticationAvailability(biometricReady = true, deviceCredentialReady = true)
    @Test fun android9And10NeverRequestUnsupportedCombinedAuthenticator() {
        for (sdk in 28..29) {
            assertEquals(AuthenticationRoute.BIOMETRIC, authenticationRoute(sdk, enrolled))
            assertEquals(AuthenticationRoute.LEGACY_CREDENTIAL, authenticationRoute(sdk, enrolled, true))
        }
    }
    @Test fun screenLockWorksWithoutStrongBiometricAcrossSupportedVersions() {
        val pinOnly = AuthenticationAvailability(deviceCredentialReady = true)
        assertTrue(pinOnly.canAuthenticate)
        for (sdk in 26..29) assertEquals(AuthenticationRoute.LEGACY_CREDENTIAL, authenticationRoute(sdk, pinOnly))
        for (sdk in 30..36) assertEquals(AuthenticationRoute.CREDENTIAL, authenticationRoute(sdk, pinOnly))
    }
    @Test fun modernAndroidSupportsCombinedAndExplicitCredentialPrompts() {
        for (sdk in 30..36) {
            assertEquals(AuthenticationRoute.BIOMETRIC_OR_CREDENTIAL, authenticationRoute(sdk, enrolled))
            assertEquals(AuthenticationRoute.CREDENTIAL, authenticationRoute(sdk, enrolled, true))
        }
    }
    @Test fun credentialPreferenceRequiresItsOwnAvailableAuthenticator() {
        val biometricOnly = AuthenticationAvailability(biometricReady = true)
        assertTrue(biometricOnly.canAuthenticateWith(false))
        assertFalse(biometricOnly.canAuthenticateWith(true))
        assertTrue(AuthenticationAvailability(deviceCredentialReady = true).canAuthenticateWith(true))
        assertFalse(AuthenticationAvailability().canAuthenticateWith(false))
    }
    @Test fun missingScreenLockNeverUnlocksOrOffersCredentialAuthentication() {
        val unavailable = AuthenticationAvailability()
        assertFalse(unavailable.canAuthenticate)
        for (sdk in 26..36) {
            assertEquals(AuthenticationRoute.UNAVAILABLE, authenticationRoute(sdk, unavailable))
            assertEquals(AuthenticationRoute.UNAVAILABLE, authenticationRoute(sdk, AuthenticationAvailability(biometricReady = true), true))
        }
    }
}
