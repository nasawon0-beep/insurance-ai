package com.insuranceai.android.security

import android.app.Activity
import android.app.KeyguardManager
import android.content.Intent
import android.os.Build
import android.os.Bundle
import android.security.keystore.KeyPermanentlyInvalidatedException
import android.view.WindowManager
import android.widget.TextView
import androidx.activity.result.contract.ActivityResultContracts
import androidx.activity.addCallback
import androidx.biometric.BiometricManager
import androidx.biometric.BiometricPrompt
import androidx.core.content.ContextCompat
import androidx.fragment.app.FragmentActivity

/** Separate, non-exported owner: sensitive-read callbacks cannot replace the login prompt's. */
class ProfileAuthenticationActivity : FragmentActivity() {
    private var completed = false
    private var signature: java.security.Signature? = null
    private val requestId get() = intent.getStringExtra("requestId").orEmpty()
    private val publicKey get() = intent.getStringExtra("publicKey").orEmpty()
    private val challenge get() = intent.getStringExtra("challenge").orEmpty()
    private val credential = registerForActivityResult(ActivityResultContracts.StartActivityForResult()) {
        if (it.resultCode == Activity.RESULT_OK) sign(null) else finishWithError("인증을 취소했습니다. 번호는 표시하지 않았습니다.")
    }
    private lateinit var prompt: BiometricPrompt

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.clearFlags(WindowManager.LayoutParams.FLAG_SECURE)
        setContentView(TextView(this).apply {
            text = "주민등록번호 조회 인증\n휴대폰 인증을 완료해 주세요."
            textSize = 20f
            gravity = android.view.Gravity.CENTER
        })
        // Never revive a partially completed sensitive operation after process death/rotation.
        if (savedInstanceState != null) { finishWithError("인증 화면이 변경되었습니다. 다시 인증해 주세요."); return }
        onBackPressedDispatcher.addCallback(this) { finishWithError("인증을 취소했습니다.") }
        val secure = getSystemService(KeyguardManager::class.java).isDeviceSecure
        if (!secure) { finishWithError("휴대폰 설정에서 PIN·패턴·비밀번호를 먼저 등록해 주세요."); return }
        if (requestId.isBlank() || publicKey.length !in 1..180 || challenge.length !in 1..64) {
            finishWithError("조회 요청이 올바르지 않습니다. 다시 시도해 주세요."); return
        }
        prompt = BiometricPrompt(this, ContextCompat.getMainExecutor(this), object : BiometricPrompt.AuthenticationCallback() {
            override fun onAuthenticationSucceeded(result: BiometricPrompt.AuthenticationResult) {
                sign(result.cryptoObject?.signature)
            }
            override fun onAuthenticationError(errorCode: Int, errString: CharSequence) {
                if (completed) return
                if (Build.VERSION.SDK_INT < 30 && errorCode == BiometricPrompt.ERROR_NEGATIVE_BUTTON) launchCredential()
                else finishWithError("인증을 완료하지 못했습니다. 다시 시도하거나 휴대폰 잠금을 사용해 주세요.")
            }
        })
        val biometric = BiometricManager.from(this).canAuthenticate(BiometricManager.Authenticators.BIOMETRIC_STRONG) == BiometricManager.BIOMETRIC_SUCCESS
        val credentialOnly = intent.getBooleanExtra("credentialOnly", false) || !biometric
        try {
            if (Build.VERSION.SDK_INT < 30 && credentialOnly) { launchCredential(); return }
            val info = BiometricPrompt.PromptInfo.Builder().setTitle("주민등록번호 조회")
                .setSubtitle("휴대폰 인증 후 이 고객의 번호만 잠시 표시합니다.")
            if (Build.VERSION.SDK_INT >= 30) {
                info.setAllowedAuthenticators(if (credentialOnly) BiometricManager.Authenticators.DEVICE_CREDENTIAL
                    else BiometricManager.Authenticators.BIOMETRIC_STRONG or BiometricManager.Authenticators.DEVICE_CREDENTIAL)
                signature = ProfileSigning.signer(publicKey)
                prompt.authenticate(info.build(), BiometricPrompt.CryptoObject(checkNotNull(signature)))
            } else {
                info.setAllowedAuthenticators(BiometricManager.Authenticators.BIOMETRIC_STRONG)
                    .setNegativeButtonText("휴대폰 잠금 사용")
                prompt.authenticate(info.build())
            }
        } catch (error: Exception) { signingError(error) }
    }

    @Suppress("DEPRECATION")
    private fun launchCredential() {
        try {
            val screen = getSystemService(KeyguardManager::class.java).createConfirmDeviceCredentialIntent(
                "주민등록번호 조회", "휴대폰 PIN·패턴·비밀번호로 인증하세요")
            if (screen == null) finishWithError("휴대폰 화면 잠금을 먼저 설정해 주세요.") else credential.launch(screen)
        } catch (_: RuntimeException) { finishWithError("휴대폰 잠금 인증 화면을 열지 못했습니다.") }
    }

    private fun sign(authorized: java.security.Signature?) {
        if (completed) return
        try {
            val signer = if (Build.VERSION.SDK_INT >= 30) checkNotNull(authorized) else ProfileSigning.signer(publicKey)
            val proof = ProfileSigning.sign(signer, challenge)
            completed = true
            setResult(Activity.RESULT_OK, Intent().putExtra("requestId", requestId).putExtra("signature", proof))
            finish()
        } catch (error: Exception) { signingError(error) }
    }
    private fun signingError(error: Exception) {
        if (error is KeyPermanentlyInvalidatedException) {
            ProfileSigning.resetInvalidatedKey()
            finishWithError("휴대폰 잠금 설정이 바뀌었습니다. 다시 눌러 조회 권한을 등록해 주세요.")
        } else finishWithError("휴대폰 인증을 확인하지 못했습니다. 다시 인증해 주세요.")
    }
    private fun finishWithError(message: String) {
        if (completed) return
        completed = true
        setResult(Activity.RESULT_CANCELED, Intent().putExtra("requestId", requestId).putExtra("error", message))
        finish()
    }
}
