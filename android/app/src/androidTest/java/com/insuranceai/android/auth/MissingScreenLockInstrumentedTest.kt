package com.insuranceai.android.auth

import android.app.KeyguardManager
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createEmptyComposeRule
import androidx.lifecycle.Lifecycle
import androidx.test.core.app.ActivityScenario
import androidx.test.platform.app.InstrumentationRegistry
import com.insuranceai.android.AppContainer
import com.insuranceai.android.InsuranceAiApplication
import com.insuranceai.android.MainActivity
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test

/** Exact rejection prerequisite: no screen lock; synthetic emulator only. */
class MissingScreenLockInstrumentedTest {
    @get:Rule val compose = createEmptyComposeRule()

    @Test fun missingScreenLockOffersSetupAndResumesWithoutBypassingAuthentication() {
        assertTrue(android.os.Build.HARDWARE in setOf("ranchu", "goldfish"))
        val instrumentation = InstrumentationRegistry.getInstrumentation()
        val app = instrumentation.targetContext.applicationContext as InsuranceAiApplication
        val keyguard = app.getSystemService(KeyguardManager::class.java)
        assertFalse("Run only on the dedicated QA emulator with its synthetic PIN cleared", keyguard.isDeviceSecure)
        val account = app.container.accountRepository
        val databaseField = AppContainer::class.java.getDeclaredField("database\$delegate").apply { isAccessible = true }
        val database = databaseField.get(app.container) as Lazy<*>
        assertFalse(database.isInitialized())

        ActivityScenario.launch(MainActivity::class.java).use { scenario ->
            compose.onNodeWithText("휴대폰 잠금 설정하고 계속").assertIsEnabled()
            compose.onNodeWithText("이메일").performTextReplacement("synthetic@example.invalid")
            compose.onNode(hasSetTextAction() and hasText("비밀번호")).performTextReplacement("synthetic-password")
            compose.onNode(isToggleable()).performClick() // Match the reviewer's PIN/pattern preference.
            compose.onNodeWithText("휴대폰 잠금 설정하고 계속").performScrollTo().performClick()
            compose.onNodeWithText("휴대폰 잠금 설정이 필요합니다").assertIsDisplayed()
            compose.onNodeWithText("나중에").performClick()
            assertFalse(account.isReady())
            assertFalse(database.isInitialized())
            compose.onNodeWithText("휴대폰 잠금 설정하고 계속").performScrollTo().performClick()
            compose.onNodeWithText("잠금 설정 열기").performClick()
            compose.waitUntil(10_000) {
                instrumentation.uiAutomation.rootInActiveWindow?.packageName?.toString() == "com.android.settings"
            }
            assertFalse(account.isReady())
            assertFalse(database.isInitialized())

            // Set a known synthetic fixture through Android's shell API, never a user's device.
            val output = android.os.ParcelFileDescriptor.AutoCloseInputStream(
                instrumentation.uiAutomation.executeShellCommand("locksettings set-pin 246810")
            ).bufferedReader().use { it.readText() }
            assertFalse("QA PIN setup failed: $output", output.contains("error", ignoreCase = true))
            compose.waitUntil(10_000) { keyguard.isDeviceSecure }
            assertTrue(keyguard.isDeviceSecure)
            instrumentation.uiAutomation.executeShellCommand("input keyevent KEYCODE_BACK").close()
            scenario.moveToState(Lifecycle.State.STARTED)
            scenario.moveToState(Lifecycle.State.RESUMED)
            compose.waitUntil(10_000) {
                compose.onAllNodesWithText("로그인 후 휴대폰 인증").fetchSemanticsNodes().isNotEmpty()
            }
            compose.onNodeWithText("로그인 후 휴대폰 인증").performScrollTo().assertIsEnabled()
            compose.onNodeWithText("휴대폰 잠금 설정하고 계속").assertDoesNotExist()
            compose.onNodeWithText("synthetic@example.invalid").assertExists()
            // Configuring a device lock alone grants neither an account session nor customer data.
            assertFalse(account.isReady())
            assertFalse(database.isInitialized())
        }
    }
}
