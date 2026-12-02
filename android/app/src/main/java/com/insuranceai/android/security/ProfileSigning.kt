package com.insuranceai.android.security

import android.os.Build
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.security.keystore.KeyPermanentlyInvalidatedException
import android.util.Base64
import androidx.biometric.BiometricManager.Authenticators
import androidx.biometric.BiometricPrompt
import androidx.core.content.ContextCompat
import androidx.fragment.app.FragmentActivity
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.security.KeyPairGenerator
import java.security.KeyStore
import java.security.Signature
import java.security.spec.ECGenParameterSpec
import kotlin.coroutines.resume
import kotlin.coroutines.resumeWithException

internal object ProfileSigning {
    private const val alias = "moadoom.profile-read.v1"
    private fun store() = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
    private fun signer(keys: KeyStore) = Signature.getInstance("SHA256withECDSA").apply {
        initSign(keys.getKey(alias, null) as java.security.PrivateKey)
    }

    /** Only the public half leaves the keystore. Signing requires a new system prompt every time. */
    fun prepare(): Pair<String, Signature> {
        val keys = store()
        if (keys.containsAlias(alias)) {
            try {
                return Base64.encodeToString(keys.getCertificate(alias).publicKey.encoded, Base64.NO_WRAP) to signer(keys)
            } catch (_: KeyPermanentlyInvalidatedException) {
                keys.deleteEntry(alias)
            }
        }
        val spec = KeyGenParameterSpec.Builder(alias, KeyProperties.PURPOSE_SIGN)
            .setAlgorithmParameterSpec(ECGenParameterSpec("secp256r1"))
            .setDigests(KeyProperties.DIGEST_SHA256)
            .setUserAuthenticationRequired(true)
        if (Build.VERSION.SDK_INT >= 30) spec.setUserAuthenticationParameters(0,
            KeyProperties.AUTH_BIOMETRIC_STRONG or KeyProperties.AUTH_DEVICE_CREDENTIAL)
        val pair = KeyPairGenerator.getInstance(KeyProperties.KEY_ALGORITHM_EC, "AndroidKeyStore")
            .apply { initialize(spec.build()) }.generateKeyPair()
        return Base64.encodeToString(pair.public.encoded, Base64.NO_WRAP) to signer(keys)
    }

    suspend fun sign(activity: FragmentActivity, signature: Signature, challenge: String): String = withContext(Dispatchers.Main.immediate) {
        suspendCancellableCoroutine { cont ->
            val prompt = BiometricPrompt(activity, ContextCompat.getMainExecutor(activity), object : BiometricPrompt.AuthenticationCallback() {
                override fun onAuthenticationError(code: Int, message: CharSequence) {
                    if (cont.isActive) cont.resumeWithException(SecurityException("재인증을 완료하지 않았습니다."))
                }
                override fun onAuthenticationSucceeded(result: BiometricPrompt.AuthenticationResult) {
                    if (!cont.isActive) return
                    try {
                        val authorized = checkNotNull(result.cryptoObject?.signature)
                        authorized.update(Base64.decode(challenge, Base64.DEFAULT))
                        cont.resume(Base64.encodeToString(authorized.sign(), Base64.NO_WRAP))
                    } catch (error: Exception) { cont.resumeWithException(error) }
                }
            })
            val info = BiometricPrompt.PromptInfo.Builder().setTitle("주민등록번호 조회").setSubtitle("등록된 PC에서 이 고객의 번호를 확인합니다.")
            if (Build.VERSION.SDK_INT >= 30) info.setAllowedAuthenticators(Authenticators.BIOMETRIC_STRONG or Authenticators.DEVICE_CREDENTIAL)
            else info.setAllowedAuthenticators(Authenticators.BIOMETRIC_STRONG).setNegativeButtonText("취소")
            cont.invokeOnCancellation { activity.runOnUiThread { prompt.cancelAuthentication() } }
            prompt.authenticate(info.build(), BiometricPrompt.CryptoObject(signature))
        }
    }
}
