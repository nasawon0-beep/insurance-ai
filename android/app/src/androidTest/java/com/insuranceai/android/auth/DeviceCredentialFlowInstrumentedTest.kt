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
        ActivityScenario.launch(MainActivity::class.java).use {
            compose.onNodeWithText("휴대폰 잠금으로 시작").performClick()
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
            compose.waitUntil(10_000) { compose.onAllNodesWithText("휴대폰 잠금으로 시작").fetchSemanticsNodes().isNotEmpty() }
            compose.onNodeWithText("동기화").assertDoesNotExist()
            compose.onNodeWithText("휴대폰 잠금으로 시작").performClick()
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
            try {
                compose.waitUntil(15_000) { compose.onAllNodesWithText("동기화").fetchSemanticsNodes().isNotEmpty() }
            } catch (e: AssertionError) {
                throw AssertionError("Authentication did not complete: " + describe(instrumentation.uiAutomation.rootInActiveWindow), e)
            }
            val encryption = (context.applicationContext as InsuranceAiApplication).container.encryptionService
            val encrypted = encryption.encrypt("synthetic QA data")
            assertEquals("synthetic QA data", encryption.decrypt(encrypted))
            compose.onNodeWithText("동기화").performClick()
            compose.onNodeWithText("PC QR 스캔").assertIsDisplayed()
        }
    }

    private fun awaitEditablePassword(): AccessibilityNodeInfo {
        val automation = InstrumentationRegistry.getInstrumentation().uiAutomation
        val deadline = SystemClock.uptimeMillis() + 15_000
        while (SystemClock.uptimeMillis() < deadline) {
            findPassword(automation.rootInActiveWindow)?.let { return it }
            SystemClock.sleep(100)
        }
        throw AssertionError("Android credential prompt did not expose the PIN field")
    }

    private fun findPassword(node: AccessibilityNodeInfo?): AccessibilityNodeInfo? {
        if (node == null) return null
        if (node.isEditable && node.isPassword) return node
        for (index in 0 until node.childCount) findPassword(node.getChild(index))?.let { return it }
        return null
    }

    private fun describe(node: AccessibilityNodeInfo?): String {
        if (node == null) return "no window"
        return "[${node.packageName}/${node.viewIdResourceName}: ${if (node.isPassword) "<password>" else node.text}]" +
            (0 until node.childCount).joinToString("") { describe(node.getChild(it)) }
    }
}
