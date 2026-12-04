package com.insuranceai.android.auth

data class AuthenticationAvailability(
    val biometricReady: Boolean = false,
    val deviceCredentialReady: Boolean = false,
    val message: String = "휴대폰 설정에서 화면 잠금(PIN·패턴·비밀번호)을 등록한 뒤 돌아와 주세요.",
) {
    val canAuthenticate: Boolean get() = biometricReady || deviceCredentialReady
    fun canAuthenticateWith(credentialOnly: Boolean): Boolean =
        if (credentialOnly) deviceCredentialReady else canAuthenticate
}

enum class AuthenticationRoute { BIOMETRIC, BIOMETRIC_OR_CREDENTIAL, CREDENTIAL, LEGACY_CREDENTIAL, UNAVAILABLE }

/** Strong biometrics and the existing screen lock remain the only accepted authenticators. */
fun authenticationRoute(sdk: Int, availability: AuthenticationAvailability, credentialOnly: Boolean = false): AuthenticationRoute = when {
    credentialOnly && !availability.deviceCredentialReady -> AuthenticationRoute.UNAVAILABLE
    availability.deviceCredentialReady && (credentialOnly || !availability.biometricReady) ->
        if (sdk >= 30) AuthenticationRoute.CREDENTIAL else AuthenticationRoute.LEGACY_CREDENTIAL
    availability.biometricReady && availability.deviceCredentialReady && sdk >= 30 -> AuthenticationRoute.BIOMETRIC_OR_CREDENTIAL
    availability.biometricReady -> AuthenticationRoute.BIOMETRIC
    else -> AuthenticationRoute.UNAVAILABLE
}
