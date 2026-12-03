package com.insuranceai.android.security

import android.os.Build
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import java.security.KeyPairGenerator
import java.security.KeyStore
import java.security.Signature
import java.security.spec.ECGenParameterSpec

/** Private keys never leave Android Keystore. Legacy credentials require a short timed key;
 * ProfileAuthenticationActivity still presents a fresh OS prompt for every signature. */
internal object ProfileSigning {
    private val alias get() = if (Build.VERSION.SDK_INT >= 30) "moadoom.profile-read.v2" else "moadoom.profile-read.v2.legacy"
    private fun store() = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }

    @Synchronized
    fun prepare(): String {
        val keys = store()
        if (!keys.containsAlias(alias)) {
            val spec = KeyGenParameterSpec.Builder(alias, KeyProperties.PURPOSE_SIGN)
                .setAlgorithmParameterSpec(ECGenParameterSpec("secp256r1"))
                .setDigests(KeyProperties.DIGEST_SHA256)
                .setUserAuthenticationRequired(true)
            if (Build.VERSION.SDK_INT >= 30) spec.setUserAuthenticationParameters(0,
                KeyProperties.AUTH_BIOMETRIC_STRONG or KeyProperties.AUTH_DEVICE_CREDENTIAL)
            else {
                @Suppress("DEPRECATION")
                spec.setUserAuthenticationValidityDurationSeconds(5)
            }
            KeyPairGenerator.getInstance(KeyProperties.KEY_ALGORITHM_EC, "AndroidKeyStore")
                .apply { initialize(spec.build()) }.generateKeyPair()
        }
        return Base64.encodeToString(keys.getCertificate(alias).publicKey.encoded, Base64.NO_WRAP)
    }

    fun signer(expectedPublicKey: String): Signature {
        val keys = store()
        check(prepare() == expectedPublicKey) { "조회 인증 등록이 변경되었습니다." }
        return Signature.getInstance("SHA256withECDSA").apply {
            initSign(keys.getKey(alias, null) as java.security.PrivateKey)
        }
    }

    fun sign(signature: Signature, challenge: String): String {
        val bytes = Base64.decode(challenge, Base64.DEFAULT)
        require(bytes.size == 32)
        signature.update(bytes)
        return Base64.encodeToString(signature.sign(), Base64.NO_WRAP)
    }

    fun resetInvalidatedKey() { store().deleteEntry(alias) }
}
