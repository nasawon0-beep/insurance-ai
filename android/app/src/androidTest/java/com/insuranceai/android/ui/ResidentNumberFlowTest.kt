package com.insuranceai.android.ui

import android.accessibilityservice.AccessibilityService
import android.os.SystemClock
import androidx.activity.compose.setContent
import androidx.compose.material3.Surface
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createEmptyComposeRule
import androidx.lifecycle.Lifecycle
import androidx.test.core.app.ActivityScenario
import androidx.test.platform.app.InstrumentationRegistry
import com.insuranceai.android.MainActivity
import com.insuranceai.android.security.ProfileCredentialInstrumentedTest
import com.insuranceai.android.sync.*
import org.junit.Assume.assumeTrue
import org.junit.Rule
import org.junit.Test

class ResidentNumberFlowTest {
    @get:Rule val compose = createEmptyComposeRule()
    @Test fun enrollThenPinRevealAutoHideCancelAndBackgroundHide() {
        val args = InstrumentationRegistry.getArguments()
        val endpoint = args.getString("profileEndpoint").orEmpty()
        assumeTrue("Synthetic TLS fixture required", endpoint.isNotBlank())
        val pin = args.getString("qaDevicePin")!!
        val preferenceValues = mutableMapOf<String, String>()
        val settings = SyncSettings(object : SyncPreferenceStore {
            override fun getString(key: String) = preferenceValues[key]
            override fun putStrings(values: Map<String, String>): Boolean { preferenceValues.putAll(values); return true }
            override fun clear(): Boolean { preferenceValues.clear(); return true }
        }, object : SyncTokenCipher {
            override fun verifyAvailable() = Unit
            override fun encrypt(plaintext: String) = plaintext
            override fun decrypt(ciphertext: String) = ciphertext
        })
        settings.save(endpoint, args.getString("profilePin")!!, args.getString("profileToken")!!)
        val model = object : CustomersModel by BlueCaptureModels() {
            override val profileReader = ProfileReader(settings, LanSyncClient())
        }
        val credential = ProfileCredentialInstrumentedTest()
        val number = "900102-" + "1" + "0".repeat(6)
        ActivityScenario.launch(MainActivity::class.java).use { scene ->
            scene.onActivity { it.setContent { MoaTheme(false) { Surface {
                ResidentNumberAction(args.getString("profileCustomer")!!, model)
            } } } }
            compose.onNodeWithText("PIN·패턴·비밀번호로 보기").performClick()
            compose.waitUntil(10_000) { compose.onAllNodesWithText("주민번호 조회 권한 등록 · 처음 한 번").fetchSemanticsNodes().isNotEmpty() }
            compose.onNodeWithText("PC 등록 코드 6자리").performTextReplacement(args.getString("profileCode")!!)
            compose.onNodeWithText("등록하고 인증").performClick()
            credential.enterPin(pin)
            compose.waitUntil(15_000) { compose.onAllNodesWithText(number).fetchSemanticsNodes().isNotEmpty() }
            compose.onNodeWithText(number).assertIsDisplayed()
            val instrumentation = InstrumentationRegistry.getInstrumentation()
            instrumentation.waitForIdleSync()
            android.os.SystemClock.sleep(500) // Wait for the composed frame to reach the display compositor.
            val capture = instrumentation.uiAutomation.takeScreenshot()
            val captureFile = java.io.File(instrumentation.targetContext.getExternalFilesDir(null), "qa-resident-number-capture.png")
            captureFile.outputStream().use { capture.compress(android.graphics.Bitmap.CompressFormat.PNG, 100, it) }
            capture.recycle()
            compose.waitUntil(35_000) { compose.onAllNodesWithText(number).fetchSemanticsNodes().isEmpty() }
            compose.onNodeWithText("PIN·패턴·비밀번호로 보기").performClick()
            credential.awaitPassword()
            val automation = InstrumentationRegistry.getInstrumentation().uiAutomation
            automation.performGlobalAction(AccessibilityService.GLOBAL_ACTION_BACK)
            SystemClock.sleep(700)
            if (android.os.Build.VERSION.SDK_INT < 30) automation.performGlobalAction(AccessibilityService.GLOBAL_ACTION_BACK)
            compose.waitUntil(10_000) { compose.onAllNodesWithText("확인 중").fetchSemanticsNodes().isEmpty() }
            compose.onNodeWithText(number).assertDoesNotExist()
            compose.onNodeWithText("주민번호 조회 권한 등록 · 처음 한 번").assertDoesNotExist()
            compose.onNodeWithText("PIN·패턴·비밀번호로 보기").performClick()
            credential.enterPin(pin)
            compose.waitUntil(15_000) { compose.onAllNodesWithText(number).fetchSemanticsNodes().isNotEmpty() }
            scene.moveToState(Lifecycle.State.STARTED)
            scene.moveToState(Lifecycle.State.RESUMED)
            compose.onNodeWithText(number).assertDoesNotExist()
        }
    }
}
