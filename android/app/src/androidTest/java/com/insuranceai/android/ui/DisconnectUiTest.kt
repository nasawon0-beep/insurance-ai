package com.insuranceai.android.ui

import android.content.ComponentName
import android.content.Intent
import android.graphics.Bitmap
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createEmptyComposeRule
import androidx.test.core.app.ActivityScenario
import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Rule
import org.junit.Test
import java.io.File

class DisconnectUiTest {
    @get:Rule val compose = createEmptyComposeRule()
    @Test fun recoveryUserCanCancelDisconnectThenDisconnectAndPrepareQrPairing() {
        val inst = InstrumentationRegistry.getInstrumentation()
        val context = inst.targetContext
        val models = SyntheticScreenModels(false)
        ActivityScenario.launch<com.insuranceai.android.MainActivity>(Intent(Intent.ACTION_MAIN).apply {
            component = ComponentName(context.packageName, com.insuranceai.android.MainActivity::class.java.name)
        }).use { scenario ->
            scenario.onActivity { a -> a.setContent {
                CompositionLocalProvider(LocalScreenModels provides models.ports()) {
                    MoaTheme(true) { SyncScreen(onAuthenticate = { ok, _ -> ok() }) }
                }
            } }
            compose.onNodeWithText("새 PC에 연결").assertIsDisplayed()
            compose.onNodeWithText("연결 해제").performClick()
            compose.onNodeWithText("PC 연결을 해제할까요?").assertIsDisplayed()
            compose.onNodeWithText("취소").performClick()
            compose.onNodeWithText("새 PC에 연결").assertIsDisplayed()
            compose.onNodeWithText("연결 해제").performClick()
            compose.onAllNodesWithText("연결 해제").onLast().performClick()
            compose.onNodeWithText("PC 연결 해제됨").assertIsDisplayed()
            compose.onNodeWithText("PC QR 스캔").assertDoesNotExist()
            compose.onNodeWithText("새 PC에 연결").performClick()
            compose.onNodeWithText("새 PC로 연결을 바꿀까요?").assertIsDisplayed()
            compose.onNodeWithText("폰 자료 정리 후 새 연결").performClick()
            compose.onNodeWithText("PC QR 스캔").assertIsDisplayed()
            compose.onNodeWithText("기존 연결 복구").assertDoesNotExist()
        }
    }
}
