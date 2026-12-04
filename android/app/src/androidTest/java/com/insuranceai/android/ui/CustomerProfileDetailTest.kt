package com.insuranceai.android.ui

import android.content.ComponentName
import android.content.Intent
import com.insuranceai.android.MainActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.layout.Column
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.*
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createEmptyComposeRule
import androidx.test.core.app.ActivityScenario
import androidx.test.platform.app.InstrumentationRegistry
import com.insuranceai.android.data.CustomerEditableFields
import com.insuranceai.android.data.local.CustomerEntity
import org.junit.Rule
import org.junit.Test

class CustomerProfileDetailTest {
    @get:Rule val compose = createEmptyComposeRule()

    @Test fun darkProfileAndBothBackPaths() = verify(true)
    @Test fun lightProfileAndBothBackPaths() = verify(false)

    private fun verify(dark: Boolean) {
        val instrumentation = InstrumentationRegistry.getInstrumentation()
        val context = instrumentation.targetContext
        val c = CustomerEntity(id="fixture", name="예시 고객", phone="010-0000-0000",
            customerStatus="가망", birthDate="1992-04-18", birthDateEstimated=true, gender="F",
            occupation="디자이너", email="sample@example.test", firstRegisteredYm="2025-03")
        ActivityScenario.launch<MainActivity>(Intent(Intent.ACTION_MAIN).apply {
            component = ComponentName(context.packageName, MainActivity::class.java.name)
        }).use { scenario ->
            scenario.onActivity { a ->
                a.setContent { MoaTheme(dark) { Surface { Column {
                    MoaBrandHeader()
                    var customerId by remember { mutableStateOf<String?>(c.id) }
                    CustomersContent(customerId, { customerId = it }, {}, {}, {}, {}, listOf(c), 0, emptyList(),
                        emptyList(), null, null, false, emptyList(), emptyList(), emptyList(), emptyList(),
                        { CustomerEditableFields(c.phone, "테스트시 예시로 12", "상담 예약", "소개 고객") },
                        { _, _, _, _, saved -> saved() }, { Text("인증 후 보기") })
                } } } }
            }
            compose.onNodeWithText("고객 목록으로").assertIsDisplayed()
            for (value in listOf("테스트시 예시로 12", "여성", "1992-04-18 (추정)", "인증 후 보기", "디자이너", "2025-03", "소개 고객"))
                compose.onNodeWithText(value).performScrollTo().assertIsDisplayed()
            compose.onNodeWithText("정보 수정").performScrollTo().assertIsDisplayed()
            compose.waitForIdle()
            scenario.onActivity { activity ->
                org.junit.Assert.assertTrue(activity.window.attributes.flags and android.view.WindowManager.LayoutParams.FLAG_SECURE == 0)
            }
            instrumentation.waitForIdleSync()
            android.os.SystemClock.sleep(500) // Wait for the composed frame to reach the display compositor.
            val capture = instrumentation.uiAutomation.takeScreenshot()
            val captureFile = java.io.File(context.getExternalFilesDir(null), if (dark) "qa-profile-dark.png" else "qa-profile-light.png")
            captureFile.outputStream().use { capture.compress(android.graphics.Bitmap.CompressFormat.PNG, 100, it) }
            capture.recycle()
            compose.onNodeWithText("정보 수정").performClick()
            compose.onNodeWithText("고객 정보 수정").assertIsDisplayed()
            scenario.onActivity { it.onBackPressedDispatcher.onBackPressed() }
            compose.onNodeWithText("고객 상세").assertIsDisplayed()
            scenario.onActivity { it.onBackPressedDispatcher.onBackPressed() }
            compose.onNodeWithText("고객 목록").assertIsDisplayed()
            compose.onNodeWithText(c.name).performClick()
            compose.onNodeWithText("메모").performScrollTo()
            compose.onNodeWithText("고객 목록으로").assertIsDisplayed().performClick()
            compose.onNodeWithText("고객 목록").assertIsDisplayed()
        }
    }
}
