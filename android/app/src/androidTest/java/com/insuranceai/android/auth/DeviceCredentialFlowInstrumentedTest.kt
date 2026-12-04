package com.insuranceai.android.auth

import android.accessibilityservice.AccessibilityService
import android.app.KeyguardManager
import android.os.Bundle
import android.os.SystemClock
import android.view.KeyEvent
import android.view.accessibility.AccessibilityNodeInfo
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createEmptyComposeRule
import androidx.test.core.app.ActivityScenario
import androidx.test.platform.app.InstrumentationRegistry
import com.insuranceai.android.InsuranceAiApplication
import com.insuranceai.android.MainActivity
import org.junit.Assert.*
import org.junit.Assume.assumeTrue
import org.junit.Rule
import org.junit.Test

/** Runs only on an isolated QA device provisioned with the synthetic PIN passed by the runner. */
class DeviceCredentialFlowInstrumentedTest {
    @get:Rule val compose = createEmptyComposeRule()

    @Test fun cancelThenEnterSystemPinUnlocksRealKeystoreAndOpensSync() {
        val instrumentation = InstrumentationRegistry.getInstrumentation()
        val context = instrumentation.targetContext
        val pin = InstrumentationRegistry.getArguments().getString("qaDevicePin").orEmpty()
        assumeTrue("Explicit synthetic QA PIN required", pin.isNotEmpty())
        assertTrue(context.getSystemService(KeyguardManager::class.java).isDeviceSecure)
        assertTrue(android.os.Build.HARDWARE in setOf("ranchu", "goldfish"))
        val container = (context.applicationContext as InsuranceAiApplication).container
        // Test-only dependency replacement; no bypass or QA flag exists in the release application.
        // Exercise the production response parser, including the provider's legacy token shape.
        val verifiedRequests = java.util.concurrent.atomic.AtomicInteger()
        val synthetic = CentralAccountClient({ path, _, _ ->
            if (path == "/user") verifiedRequests.incrementAndGet()
            if (path == "/user") org.json.JSONObject().put("id", "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
                .put("email", "synthetic@example.invalid").put("email_confirmed_at", "2026-01-01")
            else org.json.JSONObject().put("access_token", "synthetic-central-access-token-only")
                .put("refresh_token", "abc123def456").put("expires_in", 3600)
        })
        val field = AccountRepository::class.java.getDeclaredField("central").apply { isAccessible = true }
        val original = field.get(container.accountRepository)
        field.set(container.accountRepository, synthetic)
        assertSame(synthetic, field.get(container.accountRepository))
        try { ActivityScenario.launch(MainActivity::class.java).use {
            compose.onNodeWithText("이메일").performTextReplacement("synthetic@example.invalid")
            compose.onNode(hasSetTextAction() and hasText("비밀번호")).performTextReplacement("synthetic-password")
            compose.waitForIdle()
            val before = verifiedRequests.get()
            compose.onNodeWithText("로그인 후 휴대폰 인증").assertIsEnabled().performClick()
            compose.waitUntil(10_000) { verifiedRequests.get() > before }
            compose.waitForIdle()
            awaitEditablePassword()
            assertTrue(instrumentation.uiAutomation.performGlobalAction(AccessibilityService.GLOBAL_ACTION_BACK))
            val cancelledDeadline = SystemClock.uptimeMillis() + 10_000
            while (instrumentation.uiAutomation.rootInActiveWindow?.packageName?.toString() != context.packageName && SystemClock.uptimeMillis() < cancelledDeadline) {
                SystemClock.sleep(700)
                if (instrumentation.uiAutomation.rootInActiveWindow?.packageName?.toString() == "com.android.settings") {
                    // On legacy Android the first Back can close only the PIN keyboard.
                    instrumentation.uiAutomation.performGlobalAction(AccessibilityService.GLOBAL_ACTION_BACK)
                }
            }
            assertEquals(context.packageName, instrumentation.uiAutomation.rootInActiveWindow?.packageName?.toString())
            compose.waitUntil(10_000) { compose.onAllNodesWithText("로그인 후 휴대폰 인증").fetchSemanticsNodes().isNotEmpty() }
            compose.onNodeWithText("동기화").assertDoesNotExist()
            compose.onNodeWithText("이메일").performTextReplacement("synthetic@example.invalid")
            compose.onNode(hasSetTextAction() and hasText("비밀번호")).performTextReplacement("synthetic-password")
            compose.waitForIdle()
            val beforeRetry = verifiedRequests.get()
            compose.onNodeWithText("로그인 후 휴대폰 인증").assertIsEnabled().performClick()
            compose.waitUntil(10_000) { verifiedRequests.get() > beforeRetry }
            compose.waitForIdle()
            enterPin(pin)
            // Existing pre-account QA data must be explicitly cleared, exactly as a real upgrade.
            compose.waitUntil(15_000) {
                compose.onAllNodesWithText("폰 자료 정리 후 시작").fetchSemanticsNodes().isNotEmpty() ||
                    compose.onAllNodesWithText("동기화").fetchSemanticsNodes().isNotEmpty()
            }
            if (compose.onAllNodesWithText("폰 자료 정리 후 시작").fetchSemanticsNodes().isNotEmpty()) {
                compose.onNodeWithText("폰 자료 정리 후 시작").performClick()
                enterPin(pin)
            }
            try {
                compose.waitUntil(15_000) { compose.onAllNodesWithText("동기화").fetchSemanticsNodes().isNotEmpty() }
            } catch (e: AssertionError) {
                throw AssertionError("Authentication did not complete: " + describe(instrumentation.uiAutomation.rootInActiveWindow), e)
            }
            val encryption = (context.applicationContext as InsuranceAiApplication).container.encryptionService
            val encrypted = encryption.encrypt("synthetic QA data")
            assertEquals("synthetic QA data", encryption.decrypt(encrypted))
            compose.onNodeWithText("동기화").performClick()
            compose.onNode(hasScrollToNodeAction()).performScrollToNode(hasText("PC QR 스캔"))
            compose.onNodeWithText("PC QR 스캔").assertIsDisplayed()
        } } finally {
            field.set(container.accountRepository, original)
            container.accountRepository.lock()
            context.getSharedPreferences("central_account",0).edit().clear().commit()
        }
    }

    private fun enterPin(pin: String) {
        val instrumentation = InstrumentationRegistry.getInstrumentation()
            val field = awaitEditablePassword()
            field.performAction(AccessibilityNodeInfo.ACTION_FOCUS)
            assertTrue(field.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, Bundle().apply {
                putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, pin)
            }))
            if (android.os.Build.VERSION.SDK_INT < 30) {
                // The legacy credential Activity belongs to Settings, outside the target process.
                val eventTime = SystemClock.uptimeMillis()
                assertTrue(instrumentation.uiAutomation.injectInputEvent(KeyEvent(eventTime, eventTime, KeyEvent.ACTION_DOWN, KeyEvent.KEYCODE_ENTER, 0), true))
                assertTrue(instrumentation.uiAutomation.injectInputEvent(KeyEvent(eventTime, SystemClock.uptimeMillis(), KeyEvent.ACTION_UP, KeyEvent.KEYCODE_ENTER, 0), true))
            } else instrumentation.sendKeyDownUpSync(KeyEvent.KEYCODE_ENTER)
    }

    private fun awaitEditablePassword(): AccessibilityNodeInfo {
        val automation = InstrumentationRegistry.getInstrumentation().uiAutomation
        val deadline = SystemClock.uptimeMillis() + 15_000
        while (SystemClock.uptimeMillis() < deadline) {
            val root = automation.rootInActiveWindow
            // The app now has its own password field: wait for the actual OS credential Activity.
            findPassword(root)?.let { return it }
            SystemClock.sleep(100)
        }
        throw AssertionError("Android credential prompt did not expose the PIN field: " + describe(automation.rootInActiveWindow))
    }

    private fun findPassword(node: AccessibilityNodeInfo?): AccessibilityNodeInfo? {
        if (node == null) return null
        if (node.isEditable && node.isPassword && node.packageName?.toString() in setOf("com.android.settings", "com.android.systemui")) return node
        for (index in 0 until node.childCount) findPassword(node.getChild(index))?.let { return it }
        return null
    }

    private fun describe(node: AccessibilityNodeInfo?): String {
        if (node == null) return "no window"
        return "[${node.packageName}/${node.viewIdResourceName}: ${if (node.isPassword) "<password>" else node.text}]" +
            (0 until node.childCount).joinToString("") { describe(node.getChild(it)) }
    }
}
