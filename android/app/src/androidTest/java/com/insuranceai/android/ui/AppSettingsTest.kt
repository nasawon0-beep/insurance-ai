package com.insuranceai.android.ui

import android.content.ComponentName
import android.content.Intent
import com.insuranceai.android.MainActivity
import androidx.activity.compose.setContent
import androidx.compose.runtime.*
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createEmptyComposeRule
import androidx.test.core.app.ActivityScenario
import androidx.test.platform.app.InstrumentationRegistry
import com.insuranceai.android.BuildConfig
import com.insuranceai.android.UpdateInfo
import com.insuranceai.android.auth.SessionManager
import com.insuranceai.android.security.AuthenticationGate
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test

class AppSettingsTest {
    @get:Rule val compose = createEmptyComposeRule()
    private val context get() = InstrumentationRegistry.getInstrumentation().targetContext
    private fun launch() = ActivityScenario.launch<MainActivity>(Intent(Intent.ACTION_MAIN).apply {
        component = ComponentName(context.packageName, MainActivity::class.java.name)
    })

    @Test fun headerSettingsPersistsAppearanceAcrossLaunches() {
        val prefs = DisplayPreferences(context)
        val original = prefs.load()
        try {
            for ((previous, next) in listOf(original to DisplayMode.DARK, DisplayMode.DARK to DisplayMode.LIGHT, DisplayMode.LIGHT to DisplayMode.SYSTEM)) {
                launch().use { scene ->
                    scene.onActivity { activity ->
                        val session = SessionManager().apply { startSession("fixture") }
                        val models = BlueCaptureModels()
                        activity.setContent { CompositionLocalProvider(LocalScreenModels provides models.ports()) {
                            InsuranceAiApp(session, AuthenticationGate(), com.insuranceai.android.auth.AuthenticationAvailability(biometricReady = true)) { _, _ -> }
                        } }
                    }
                    compose.onNodeWithText("설정").performClick()
                    compose.onNodeWithText(previous.label).assertIsSelected()
                    compose.onNodeWithText(next.label).performClick().assertIsSelected()
                    compose.onNodeWithText("현재 설치 버전", substring = true).assertExists()
                    assertEquals(next, prefs.load())
                    compose.onNodeWithText("닫기").performClick()
                }
            }
        } finally { prefs.save(original) }
    }

    @Test fun manualVersionCheckDistinguishesAvailableLatestPreviewAndOffline() {
        val current = BuildConfig.VERSION_CODE
        fun info(code: Int) = UpdateInfo("예시-$code", "https://example.test/app.apk", "변경 내용 예시", false, code)
        val responses = listOf(info(current+1), info(current), info(current-1), null).iterator()
        var downloads = 0
        launch().use { scene ->
            scene.onActivity { activity -> activity.setContent { MoaTheme(false) {
                AppSettingsDialog(DisplayMode.LIGHT, {}, { responses.next() }, { downloads++ }, {}, storeBuild = false)
            } } }
            fun check() = compose.onNodeWithText("업데이트 확인").performScrollTo().performClick()
            check()
            compose.onNodeWithText("변경 내용 예시").assertExists()
            compose.onNodeWithText("새 버전 다운로드").performScrollTo().performClick()
            compose.runOnIdle { assertEquals(1, downloads) }
            check()
            compose.onNodeWithText("최신 버전입니다.").assertExists()
            compose.onNodeWithText("새 버전 다운로드").assertDoesNotExist()
            check()
            compose.onNodeWithText("공식 배포판보다 높은", substring=true).assertExists()
            check()
            compose.onNodeWithText("공식 배포 버전을 확인하지 못했습니다.", substring=true).assertExists()
        }
    }
}
