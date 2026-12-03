package com.insuranceai.android.auth

import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createEmptyComposeRule
import androidx.test.core.app.ActivityScenario
import androidx.test.platform.app.InstrumentationRegistry
import com.insuranceai.android.AppContainer
import com.insuranceai.android.InsuranceAiApplication
import com.insuranceai.android.MainActivity
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test

/** Run in a fresh instrumentation process. Account login must precede all business database creation. */
class MainAccountGateInstrumentedTest {
    @get:Rule val compose = createEmptyComposeRule()
    @Test fun signedOutLaunchNeverInitializesBusinessDatabase() {
        val app = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as InsuranceAiApplication
        assertFalse(app.container.accountRepository.isReady())
        val field = AppContainer::class.java.getDeclaredField("database\$delegate").apply { isAccessible = true }
        val lazyDatabase = field.get(app.container) as Lazy<*>
        assertFalse(lazyDatabase.isInitialized())
        ActivityScenario.launch(MainActivity::class.java).use { scenario ->
            compose.onNodeWithText("모아둠 계정 로그인").assertIsDisplayed()
            compose.onNodeWithText("로그인 후 휴대폰 인증").assertIsNotEnabled()
            compose.onNodeWithText("동기화").assertDoesNotExist()
            compose.waitForIdle()
            assertFalse(lazyDatabase.isInitialized())
            assertTrue(android.os.Build.HARDWARE in setOf("ranchu", "goldfish"))
            // Capture only the signed-out QA screen; release FLAG_SECURE remains enabled in the shipped app.
            scenario.onActivity { it.window.clearFlags(android.view.WindowManager.LayoutParams.FLAG_SECURE) }
            compose.waitForIdle()
            val instrumentation = InstrumentationRegistry.getInstrumentation()
            val screenshot = instrumentation.uiAutomation.takeScreenshot()
            val output = java.io.File(instrumentation.targetContext.getExternalFilesDir(null), "qa-account-login.png")
            output.outputStream().use { screenshot.compress(android.graphics.Bitmap.CompressFormat.PNG, 100, it) }
            screenshot.recycle()
            scenario.onActivity { it.window.addFlags(android.view.WindowManager.LayoutParams.FLAG_SECURE) }
        }
    }
}
