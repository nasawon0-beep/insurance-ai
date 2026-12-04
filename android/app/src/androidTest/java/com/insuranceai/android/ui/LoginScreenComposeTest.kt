package com.insuranceai.android.ui

import androidx.activity.compose.setContent
import androidx.compose.runtime.mutableStateOf
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createEmptyComposeRule
import androidx.test.core.app.ActivityScenario
import com.insuranceai.android.MainActivity
import com.insuranceai.android.auth.AuthenticationAvailability
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test

class LoginScreenComposeTest {
    @get:Rule val compose = createEmptyComposeRule()
    @Test fun productionEntryAllowsConfiguredScreenLockOnRealAndroidRuntime() {
        val context = androidx.test.platform.app.InstrumentationRegistry.getInstrumentation().targetContext
        val keyguard = context.getSystemService(android.app.KeyguardManager::class.java)
        org.junit.Assume.assumeTrue("QA device must have a screen lock", keyguard.isDeviceSecure)
        if (android.os.Build.VERSION.SDK_INT in 28..29) {
            assertEquals(androidx.biometric.BiometricManager.BIOMETRIC_ERROR_UNSUPPORTED,
                androidx.biometric.BiometricManager.from(context).canAuthenticate(
                    androidx.biometric.BiometricManager.Authenticators.BIOMETRIC_STRONG or androidx.biometric.BiometricManager.Authenticators.DEVICE_CREDENTIAL))
        }
        ActivityScenario.launch(MainActivity::class.java).use {
            compose.onNodeWithText("로그인 후 휴대폰 인증").assertIsNotEnabled()
            compose.onNodeWithText("이메일").performTextReplacement("synthetic@example.invalid")
            compose.onNode(hasSetTextAction() and hasText("비밀번호")).performTextReplacement("synthetic-password")
            compose.onNodeWithText("로그인 후 휴대폰 인증").assertIsEnabled()
            compose.onNodeWithText("생체 인증을 사용할 수 없습니다").assertDoesNotExist()
        }
    }
    @Test fun registeredScreenLockStartsEvenWhenBiometricsAreUnavailable() {
        var attempts = 0
        ActivityScenario.launch(MainActivity::class.java).use { scenario ->
            scenario.onActivity { it.setContent {
                LoginScreen(AuthenticationAvailability(deviceCredentialReady = true)) { attempts++; it("취소됨") }
            } }
            compose.onNodeWithText("휴대폰 잠금으로 시작").assertIsEnabled().performClick()
            compose.onNodeWithText("인증 실패: 취소됨").assertIsDisplayed()
            assertEquals(1, attempts)
        }
    }
    @Test fun securitySetupReturnRefreshesDisabledActionAndOffersCredentialFallback() {
        val availability = mutableStateOf(AuthenticationAvailability())
        var settings = 0
        var credential = 0
        var biometric = 0
        ActivityScenario.launch(MainActivity::class.java).use { scenario ->
            scenario.onActivity { it.setContent {
                LoginScreen(availability.value,
                    onSecuritySettings = { settings++ },
                    onCredentialAuthenticate = { credential++ },
                    onAuthenticate = { biometric++ })
            } }
            compose.onNodeWithText("휴대폰 잠금 설정하고 계속").assertIsEnabled().performClick()
            compose.onNodeWithText("휴대폰 잠금 설정이 필요합니다").assertIsDisplayed()
            compose.onNodeWithText("잠금 설정 열기").performClick()
            assertEquals(1, settings)
            compose.runOnIdle { availability.value = AuthenticationAvailability(biometricReady = true, deviceCredentialReady = true) }
            compose.onNodeWithText("인증하고 시작").assertIsEnabled()
            compose.onNodeWithText("PIN·패턴·비밀번호로 인증").performClick()
            assertEquals(1, credential)
            assertEquals(0, biometric)
        }
    }
}
