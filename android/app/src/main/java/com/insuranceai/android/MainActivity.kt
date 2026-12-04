package com.insuranceai.android

import android.app.AlertDialog

import android.content.res.Configuration
import android.content.Intent
import android.provider.Settings
import android.graphics.Color
import android.net.Uri
import android.os.Bundle

import android.view.WindowManager
import android.view.Window
import androidx.activity.compose.setContent
import androidx.compose.runtime.getValue
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.remember
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.core.view.WindowCompat
import androidx.fragment.app.FragmentActivity
import androidx.lifecycle.lifecycleScope
import androidx.lifecycle.ViewModelStore
import androidx.lifecycle.ViewModelStoreOwner
import androidx.lifecycle.viewmodel.compose.LocalViewModelStoreOwner
import com.insuranceai.android.auth.BiometricAuthManager
import com.insuranceai.android.auth.AuthenticationAvailability
import com.insuranceai.android.auth.SessionManager

import com.insuranceai.android.ui.InsuranceAiApp
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import java.util.UUID

class MainActivity : FragmentActivity() {
    private lateinit var biometricAuthManager: BiometricAuthManager
    private val sessionManager = SessionManager()
    private var authenticationAvailability by mutableStateOf(AuthenticationAvailability())

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (shouldProtectScreen(BuildConfig.DEBUG)) {
            window.setFlags(WindowManager.LayoutParams.FLAG_SECURE, WindowManager.LayoutParams.FLAG_SECURE)
        } else {
            window.clearFlags(WindowManager.LayoutParams.FLAG_SECURE)
        }
        WindowCompat.setDecorFitsSystemWindows(window, false)
        window.statusBarColor = Color.TRANSPARENT
        window.navigationBarColor = Color.TRANSPARENT
        val darkMode = resources.configuration.uiMode and Configuration.UI_MODE_NIGHT_MASK ==
            Configuration.UI_MODE_NIGHT_YES
        applySystemBarAppearance(window, useDarkIcons = shouldUseDarkSystemBarIcons(if (darkMode) 0.08f else 0.96f))
        biometricAuthManager = BiometricAuthManager(this)
        authenticationAvailability = biometricAuthManager.availability()

        // 앱 시작 5초 후 확인하며, 사용자 동의 시 브라우저 다운로드와 Android 설치 승인을 안내합니다.
        lifecycleScope.launch {
            delay(5000)
            checkForUpdates()
        }

        setContent {
            val container = (application as InsuranceAiApplication).container
            val accountState by container.accountRepository.state.collectAsState()
            LaunchedEffect(accountState.ready) {
                if (accountState.ready) container.foregroundSyncLifecycleCoordinator.resume(
                    sessionValid = sessionManager.isSessionValid(),
                    connectionConfigured = container.syncSettings.isReadyForAutomaticSync(),
                )
            }
            com.insuranceai.android.ui.AccountGate(
                repository = container.accountRepository,
                availability = authenticationAvailability,
                onSecuritySettings = ::openDeviceLockSettings,
                authenticate = { credential, success, error -> authenticate(success, error, credential) },
                clearLocalData = { container.syncRepository.prepareNewPc() },
                beforeLogout = { sessionManager.endSession(); container.accountRepository.lock() },
            ) {
            // Clear account-owned navigation state on lock/logout without clearing the Activity's
            // BiometricViewModel, whose callbacks must survive cancellation and subsequent login.
            val accountViewModels = remember {
                object : ViewModelStoreOwner { override val viewModelStore = ViewModelStore() }
            }
            DisposableEffect(accountViewModels) { onDispose { accountViewModels.viewModelStore.clear() } }
            CompositionLocalProvider(LocalViewModelStoreOwner provides accountViewModels) {
            InsuranceAiApp(
                startAtSync = !container.syncSettings.isConfigured(),
                sessionManager = sessionManager,
                authenticationGate = container.authenticationGate,
                authenticationAvailability = authenticationAvailability,
                onSecuritySettings = ::openDeviceLockSettings,
                onCredentialAuthenticate = { success, error -> authenticate(success, error, credentialOnly = true) },
                onDownloadUpdate = ::downloadUpdate,
                onAuthenticate = { onSuccess, onError ->
                    authenticate(onSuccess, onError)
                }
            )
            }
            }
        }
        lifecycleScope.launch {
            while (true) {
                delay(10_000)
                val account = (application as InsuranceAiApplication).container.accountRepository
                if (!sessionManager.isSessionValid() || !account.isReady()) account.lock()
            }
        }
    }

    private fun openDeviceLockSettings() {
        // Request the OS enrollment UI without requesting device-administrator privileges.
        for (action in listOf(android.app.admin.DevicePolicyManager.ACTION_SET_NEW_PASSWORD, Settings.ACTION_SECURITY_SETTINGS)) {
            try { startActivity(Intent(action)); return }
            catch (_: android.content.ActivityNotFoundException) { }
            catch (_: SecurityException) { }
        }
        AlertDialog.Builder(this).setTitle("휴대폰 잠금 설정")
            .setMessage("휴대폰 설정에서 PIN·패턴·비밀번호를 설정한 뒤 모아둠으로 돌아와 주세요.")
            .setPositiveButton("확인", null).show()
    }

    private fun authenticate(onSuccess: () -> Unit, onError: (String) -> Unit, credentialOnly: Boolean = false) {
        val container = (application as InsuranceAiApplication).container
        biometricAuthManager.authenticate(
            onSuccess = {
                sessionManager.startSession(UUID.randomUUID().toString())
                container.authenticationGate.onAuthenticationSucceeded()
                lifecycleScope.launch {
                    if (!container.accountRepository.isReady()) return@launch
                    container.foregroundSyncLifecycleCoordinator.resume(
                        sessionValid = sessionManager.isSessionValid() && container.accountRepository.isReady(),
                        connectionConfigured = container.syncSettings.isReadyForAutomaticSync(),
                    )
                }
                onSuccess()
            },
            onError = { error ->
                container.authenticationGate.onAuthenticationCancelled()
                authenticationAvailability = biometricAuthManager.availability()
                onError(error)
            },
            credentialOnly = credentialOnly || container.accountRepository.state.value.credentialOnly,
        )
    }

    private suspend fun checkForUpdates() {
        val updateChecker = UpdateChecker(this)
        val update = updateChecker.checkForUpdate()

        if (update != null) {
            showUpdateDialog(update)
        }
    }

    private fun showUpdateDialog(update: UpdateInfo) {
        AlertDialog.Builder(this)
            .setTitle("업데이트 가능")
            .setMessage("현재 설치 버전 ${BuildConfig.VERSION_NAME} → 새 버전 ${update.version}\n\n${update.changelog}")
            .setPositiveButton("업데이트") { _, _ ->
                downloadUpdate(update.downloadUrl)
            }
            .setNegativeButton("나중에", null)
            .setCancelable(!update.required)
            .show()
    }

    private fun downloadUpdate(url: String) {
        if (url == "onestore" && BuildConfig.APPLICATION_ID == "com.flowon.moadoom") {
            startActivity(Intent(Intent.ACTION_VIEW, Uri.parse("https://onestore.co.kr/userpoc/apps/view?pid=0001013779")))
            return
        }
        if (!UpdateMetadataPolicy.allowedDownload(url)) return
        try {
            // Browser handles GitHub's HTTPS asset redirect and download notification.
            // Opening the APK requires Android's explicit install approval; no silent install.
            startActivity(android.content.Intent(android.content.Intent.ACTION_VIEW, Uri.parse(url)))
        } catch (_: android.content.ActivityNotFoundException) {
            AlertDialog.Builder(this)
                .setTitle("다운로드 앱이 없습니다")
                .setMessage("브라우저를 활성화한 뒤 다시 시도하세요. 기존 모아둠 앱을 삭제하지 마세요.")
                .setPositiveButton("확인", null).show()
        }
    }

    override fun onUserInteraction() {
        super.onUserInteraction()
        sessionManager.updateActivity()
    }

    override fun onResume() {
        super.onResume()
        if (::biometricAuthManager.isInitialized) authenticationAvailability = biometricAuthManager.availability()
        val container = (application as InsuranceAiApplication).container
        lifecycleScope.launch {
            if (!sessionManager.isSessionValid() || !container.accountRepository.isReady()) return@launch
            container.foregroundSyncLifecycleCoordinator.resume(
                sessionValid = sessionManager.isSessionValid() && container.accountRepository.isReady(),
                connectionConfigured = container.syncSettings.isReadyForAutomaticSync(),
            )
        }
    }
}

fun shouldProtectScreen(isDebug: Boolean): Boolean = !isDebug

fun shouldUseDarkSystemBarIcons(appSurfaceLuminance: Float): Boolean = appSurfaceLuminance >= 0.5f

fun applySystemBarAppearance(window: Window, useDarkIcons: Boolean) {
    WindowCompat.getInsetsController(window, window.decorView).apply {
        isAppearanceLightStatusBars = useDarkIcons
        isAppearanceLightNavigationBars = useDarkIcons
    }
}
