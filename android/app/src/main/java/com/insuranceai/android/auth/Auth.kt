package com.insuranceai.android.auth

import android.app.Activity
import android.app.KeyguardManager
import android.os.Build
import androidx.activity.result.contract.ActivityResultContracts
import androidx.biometric.BiometricManager
import androidx.biometric.BiometricPrompt
import androidx.core.content.ContextCompat
import androidx.fragment.app.FragmentActivity

class BiometricAuthManager(private val activity: FragmentActivity) {
    private val keyguard = activity.getSystemService(KeyguardManager::class.java)
    private data class Request(val success: () -> Unit, val error: (String) -> Unit, val failed: () -> Unit)
    private var request: Request? = null
    private val credentialLauncher = activity.registerForActivityResult(ActivityResultContracts.StartActivityForResult()) { result ->
        if (result.resultCode == Activity.RESULT_OK) complete() else fail("휴대폰 잠금 인증을 취소했습니다. 다시 인증해 주세요.")
    }
    private val prompt = BiometricPrompt(activity, ContextCompat.getMainExecutor(activity),
        object : BiometricPrompt.AuthenticationCallback() {
            override fun onAuthenticationSucceeded(result: BiometricPrompt.AuthenticationResult) = complete()
            override fun onAuthenticationError(errorCode: Int, errString: CharSequence) {
                if (request == null) return
                if (errorCode == BiometricPrompt.ERROR_NEGATIVE_BUTTON && keyguard.isDeviceSecure) {
                    try { launchCredential() } catch (_: RuntimeException) {
                        fail("휴대폰 잠금 인증 화면을 열지 못했습니다. 설정을 확인한 뒤 다시 시도해 주세요.")
                    }
                } else fail(errString.toString())
            }
            override fun onAuthenticationFailed() { request?.failed?.invoke() }
        }
    )

    fun availability(): AuthenticationAvailability {
        // The combined STRONG | CREDENTIAL query returns UNSUPPORTED on API 28–29.
        val status = BiometricManager.from(activity).canAuthenticate(BiometricManager.Authenticators.BIOMETRIC_STRONG)
        val biometric = status == BiometricManager.BIOMETRIC_SUCCESS || status == BiometricManager.BIOMETRIC_STATUS_UNKNOWN
        val credential = keyguard.isDeviceSecure
        return AuthenticationAvailability(biometric, credential, when {
            biometric -> "생체 인증 또는 휴대폰 화면 잠금으로 고객 자료를 보호합니다."
            credential -> "생체 인증을 사용할 수 없어도 휴대폰 PIN·패턴·비밀번호로 시작할 수 있습니다."
            else -> "휴대폰 설정에서 화면 잠금(PIN·패턴·비밀번호)을 등록한 뒤 돌아와 주세요."
        })
    }

    fun authenticate(onSuccess: () -> Unit, onError: (String) -> Unit, onFailedAttempt: () -> Unit = {}, credentialOnly: Boolean = false) {
        // Authentication may follow an asynchronous account response; Android UI must use the host thread.
        if (android.os.Looper.myLooper() != android.os.Looper.getMainLooper()) {
            activity.runOnUiThread { authenticate(onSuccess, onError, onFailedAttempt, credentialOnly) }
            return
        }
        if (request != null) { onError("진행 중인 인증을 먼저 완료하거나 취소해 주세요."); return }
        val available = availability()
        val route = authenticationRoute(Build.VERSION.SDK_INT, available, credentialOnly)
        if (route == AuthenticationRoute.UNAVAILABLE) { onError(available.message); return }
        request = Request(onSuccess, onError, onFailedAttempt)
        try {
            if (route == AuthenticationRoute.LEGACY_CREDENTIAL) launchCredential() else launchPrompt(route)
        } catch (error: RuntimeException) {
            android.util.Log.w("MoaDoomAuth", "Device authentication UI failed", error)
            fail("인증 화면을 열지 못했습니다. 휴대폰 잠금 설정을 확인한 뒤 다시 시도해 주세요.")
        }
    }

    private fun launchPrompt(route: AuthenticationRoute) {
        val authenticators = when (route) {
            AuthenticationRoute.CREDENTIAL -> BiometricManager.Authenticators.DEVICE_CREDENTIAL
            AuthenticationRoute.BIOMETRIC_OR_CREDENTIAL -> BiometricManager.Authenticators.BIOMETRIC_STRONG or BiometricManager.Authenticators.DEVICE_CREDENTIAL
            else -> BiometricManager.Authenticators.BIOMETRIC_STRONG
        }
        val builder = BiometricPrompt.PromptInfo.Builder()
            .setTitle("모아둠 잠금 해제")
            .setSubtitle("생체 인증 또는 휴대폰 화면 잠금으로 인증하세요")
            .setAllowedAuthenticators(authenticators)
        if (route == AuthenticationRoute.BIOMETRIC) {
            builder.setNegativeButtonText(if (keyguard.isDeviceSecure) "휴대폰 잠금 사용" else "취소")
        }
        prompt.authenticate(builder.build())
    }

    @Suppress("DEPRECATION")
    private fun launchCredential() {
        if (Build.VERSION.SDK_INT >= 30) { launchPrompt(AuthenticationRoute.CREDENTIAL); return }
        val intent = keyguard.createConfirmDeviceCredentialIntent(
            "모아둠 잠금 해제", "휴대폰 PIN·패턴·비밀번호로 인증하세요"
        )
        if (intent == null) fail("휴대폰 화면 잠금을 먼저 설정해 주세요.") else credentialLauncher.launch(intent)
    }

    private fun complete() { val pending = request; request = null; pending?.success?.invoke() }
    private fun fail(message: String) { val pending = request; request = null; pending?.error?.invoke(message) }
}

class SessionManager(
    private val timeoutMillis: Long = 5 * 60 * 1000L,
    private val now: () -> Long = { System.currentTimeMillis() }
) {
    private var sessionToken: String? = null
    private var lastActivityTime: Long = 0L

    fun startSession(token: String) {
        sessionToken = token
        lastActivityTime = now()
    }

    fun isSessionValid(): Boolean {
        val token = sessionToken ?: return false
        return token.isNotBlank() && now() - lastActivityTime < timeoutMillis
    }

    fun updateActivity() {
        if (sessionToken != null) lastActivityTime = now()
    }

    fun endSession() {
        sessionToken = null
        lastActivityTime = 0L
    }
}
