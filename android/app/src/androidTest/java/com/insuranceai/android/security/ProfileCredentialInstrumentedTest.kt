package com.insuranceai.android.security

import android.accessibilityservice.AccessibilityService
import android.app.Activity
import android.content.Intent
import android.os.Bundle
import android.os.SystemClock
import android.util.Base64
import android.view.KeyEvent
import android.view.accessibility.AccessibilityNodeInfo
import androidx.test.core.app.ActivityScenario
import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Assert.*
import org.junit.Assume.assumeTrue
import org.junit.Test
import java.security.KeyFactory
import java.security.Signature
import java.security.spec.X509EncodedKeySpec
import java.util.UUID

/** Only the synthetic QA emulator and explicitly supplied test PIN may run this test. */
class ProfileCredentialInstrumentedTest {
    @Test fun freshSystemPinSignsExactChallengeAndNextCancellationReturnsNoProof() {
        val instrumentation = InstrumentationRegistry.getInstrumentation()
        val context = instrumentation.targetContext
        val pin = InstrumentationRegistry.getArguments().getString("qaDevicePin").orEmpty()
        assumeTrue("Explicit synthetic QA PIN required", pin.isNotEmpty())
        assertTrue(android.os.Build.HARDWARE in setOf("ranchu", "goldfish"))
        val publicKey = ProfileSigning.prepare()
        val args = InstrumentationRegistry.getArguments()
        val biometricRequested = args.getString("qaBiometric") == "true"
        if (biometricRequested) assertEquals(androidx.biometric.BiometricManager.BIOMETRIC_SUCCESS,
            androidx.biometric.BiometricManager.from(context).canAuthenticate(androidx.biometric.BiometricManager.Authenticators.BIOMETRIC_STRONG))
        val endpoint = args.getString("profileEndpoint").orEmpty()
        val connection = if (endpoint.isBlank()) null else com.insuranceai.android.sync.SyncConnection(
            endpoint, args.getString("profilePin")!!, args.getString("profileToken")!!)
        val client = com.insuranceai.android.sync.LanSyncClient()
        fun post(action: String, body: org.json.JSONObject): org.json.JSONObject = kotlinx.coroutines.runBlocking {
            client.post(checkNotNull(connection), "/v1/profile-read/$action", body.put("key", publicKey))
        }
        val customerId = args.getString("profileCustomer").orEmpty()
        val challenge = if (connection == null) ByteArray(32).apply { java.security.SecureRandom().nextBytes(this) } else {
            try {
                post("challenge", org.json.JSONObject().put("customer_id", customerId))
                fail("Unregistered signer was accepted")
            } catch (expected: com.insuranceai.android.sync.LanSyncHttpException) { assertEquals(428, expected.statusCode) }
            post("enroll", org.json.JSONObject().put("code", args.getString("profileCode")))
            Base64.decode(post("challenge", org.json.JSONObject().put("customer_id", customerId)).getString("challenge"), Base64.DEFAULT)
        }
        fun request(id: String, credentialOnly: Boolean = !biometricRequested) = Intent(context, ProfileAuthenticationActivity::class.java)
            .putExtra("requestId", id).putExtra("publicKey", publicKey)
            .putExtra("challenge", Base64.encodeToString(challenge, Base64.NO_WRAP))
            .putExtra("credentialOnly", credentialOnly)
        val returned = java.util.concurrent.atomic.AtomicReference<androidx.activity.result.ActivityResult?>()
        lateinit var launcher: androidx.activity.result.ActivityResultLauncher<Intent>
        fun awaitResult(): androidx.activity.result.ActivityResult {
            val deadline = SystemClock.uptimeMillis() + 15_000
            while (returned.get() == null && SystemClock.uptimeMillis() < deadline) SystemClock.sleep(100)
            return checkNotNull(returned.getAndSet(null)) { "Profile authentication did not return a result" }
        }
        ActivityScenario.launch(com.insuranceai.android.MainActivity::class.java).use { host ->
        host.onActivity { activity ->
            launcher = activity.activityResultRegistry.register("profile-qa", androidx.activity.result.contract.ActivityResultContracts.StartActivityForResult()) { returned.set(it) }
        }
        val id = UUID.randomUUID().toString()
        host.onActivity { launcher.launch(request(id)) }
        run {
            if (biometricRequested) println("QA_BIOMETRIC_PROMPT_READY") else enterPin(pin)
            val result = awaitResult()
            instrumentation.waitForIdleSync()
            SystemClock.sleep(300)
            assertEquals(Activity.RESULT_OK, result.resultCode)
            assertEquals(id, checkNotNull(result.data).getStringExtra("requestId"))
            val proof = Base64.decode(checkNotNull(result.data).getStringExtra("signature"), Base64.DEFAULT)
            val key = KeyFactory.getInstance("EC").generatePublic(X509EncodedKeySpec(Base64.decode(publicKey, Base64.DEFAULT)))
            assertTrue(Signature.getInstance("SHA256withECDSA").run { initVerify(key); update(challenge); verify(proof) })
            if (connection != null) {
                val body = org.json.JSONObject().put("customer_id", customerId)
                    .put("signature", checkNotNull(result.data).getStringExtra("signature"))
                val revealed = post("reveal", body)
                assertEquals("900102" + "1" + "0".repeat(6), revealed.getString("rrn").replace("-", ""))
                try { post("reveal", body); fail("Replayed proof was accepted") }
                catch (expected: com.insuranceai.android.sync.LanSyncHttpException) { assertEquals(403, expected.statusCode) }
            }
            challenge[0] = (challenge[0].toInt() xor 1).toByte()
            assertFalse(Signature.getInstance("SHA256withECDSA").run { initVerify(key); update(challenge); verify(proof) })
        }
        // Even within a legacy timed-key window, a second request must open a fresh OS prompt.
        host.onActivity { launcher.launch(request(UUID.randomUUID().toString(), true)) }
        run {
            awaitPassword()
            instrumentation.uiAutomation.performGlobalAction(AccessibilityService.GLOBAL_ACTION_BACK)
            SystemClock.sleep(700)
            if (findPassword(instrumentation.uiAutomation.rootInActiveWindow) != null)
                instrumentation.uiAutomation.performGlobalAction(AccessibilityService.GLOBAL_ACTION_BACK)
            val result = awaitResult()
            instrumentation.waitForIdleSync()
            SystemClock.sleep(300)
            assertEquals(Activity.RESULT_CANCELED, result.resultCode)
            assertNull(result.data?.getStringExtra("signature"))
        }
        host.onActivity { launcher.unregister() }
        }
    }

    internal fun enterPin(pin: String) {
        val instrumentation = InstrumentationRegistry.getInstrumentation()
        val field = awaitPassword()
        field.performAction(AccessibilityNodeInfo.ACTION_FOCUS)
        assertTrue(field.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, Bundle().apply {
            putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, pin)
        }))
        val time = SystemClock.uptimeMillis()
        assertTrue(instrumentation.uiAutomation.injectInputEvent(KeyEvent(time, time, KeyEvent.ACTION_DOWN, KeyEvent.KEYCODE_ENTER, 0), true))
        assertTrue(instrumentation.uiAutomation.injectInputEvent(KeyEvent(time, SystemClock.uptimeMillis(), KeyEvent.ACTION_UP, KeyEvent.KEYCODE_ENTER, 0), true))
    }
    internal fun awaitPassword(): AccessibilityNodeInfo {
        val automation = InstrumentationRegistry.getInstrumentation().uiAutomation
        val deadline = SystemClock.uptimeMillis() + 15_000
        while (SystemClock.uptimeMillis() < deadline) {
            findPassword(automation.rootInActiveWindow)?.let { return it }
            SystemClock.sleep(100)
        }
        throw AssertionError("Fresh Android credential prompt did not appear")
    }
    private fun findPassword(node: AccessibilityNodeInfo?): AccessibilityNodeInfo? {
        if (node == null) return null
        if (node.isEditable && node.isPassword && node.packageName?.toString() in setOf("com.android.settings", "com.android.systemui")) return node
        for (index in 0 until node.childCount) findPassword(node.getChild(index))?.let { return it }
        return null
    }
}
