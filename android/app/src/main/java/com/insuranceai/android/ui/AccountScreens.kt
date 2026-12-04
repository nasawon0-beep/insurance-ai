package com.insuranceai.android.ui

import android.content.Intent
import android.net.Uri
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import com.insuranceai.android.auth.AccountRepository
import com.insuranceai.android.auth.AuthenticationAvailability
import kotlinx.coroutines.launch
import kotlinx.coroutines.CancellationException

data class AccountActions(val email: String, val credentialOnly: Boolean,
    val preference: (Boolean) -> Unit, val logout: () -> Unit)
val LocalAccountActions = staticCompositionLocalOf<AccountActions?> { null }

@Composable
fun AccountGate(repository: AccountRepository, availability: AuthenticationAvailability,
    onSecuritySettings: () -> Unit,
    authenticate: (Boolean, () -> Unit, (String) -> Unit) -> Unit,
    clearLocalData: suspend () -> Unit, beforeLogout: () -> Unit,
    content: @Composable () -> Unit) {
    val state by repository.state.collectAsState()
    val scope = rememberCoroutineScope()
    var email by remember { mutableStateOf("") }
    // Password intentionally not saveable: never persisted in saved-instance state.
    var password by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    var showPasswordLogin by remember { mutableStateOf(false) }
    var logoutConfirm by remember { mutableStateOf(false) }
    var showLockSetup by remember { mutableStateOf(false) }
    val canUnlock = availability.canAuthenticateWith(state.credentialOnly)
    val context = LocalContext.current
    DisposableEffect(repository) { onDispose { repository.cancelPendingLogin() } }
    fun failure(cause: Throwable) {
        if (cause is CancellationException) throw cause
        error = when (cause) {
            is com.insuranceai.android.auth.AccountResponseInvalid,
            is com.insuranceai.android.auth.AccountLoginRequired,
            is com.insuranceai.android.auth.AccountNetworkUnavailable -> cause.message
            is IllegalArgumentException -> "이메일과 비밀번호를 확인해 주세요."
            else -> "로그인을 완료하지 못했습니다. 휴대폰 잠금을 다시 인증한 뒤 시도해 주세요."
        }
        busy = false
    }
    fun unlock(credential: Boolean) {
        authenticate(credential, {
            scope.launch {
                try { repository.unlock(); showPasswordLogin = false; busy = false }
                catch (cause: Throwable) { failure(cause); if (cause is com.insuranceai.android.auth.AccountLoginRequired) showPasswordLogin = true }
            }
        }, { repository.cancelPendingLogin(); error = it; busy = false })
    }
    if (state.ready) {
        CompositionLocalProvider(LocalAccountActions provides AccountActions(state.email, state.credentialOnly,
            repository::preferCredential, { logoutConfirm = true })) { content() }
    } else MoaTheme {
        Surface(Modifier.fillMaxSize().safeDrawingPadding().imePadding()) {
            Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(24.dp),
                verticalArrangement = Arrangement.Center) {
                Text("모아둠", style = MaterialTheme.typography.headlineLarge)
                Spacer(Modifier.height(16.dp))
                Text(if (state.saved && !showPasswordLogin) "다시 오셨네요" else "모아둠 계정 로그인", style = MaterialTheme.typography.headlineSmall)
                Text("PC 프로그램과 같은 계정으로 로그인하세요. 한 번에 PC 한 대와 연결합니다.")
                Spacer(Modifier.height(20.dp))
                if (!state.saved || showPasswordLogin) {
                    OutlinedTextField(email, { email = it }, enabled = !busy, label = { Text("이메일") },
                        singleLine = true, keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Email), modifier = Modifier.fillMaxWidth())
                    OutlinedTextField(password, { password = it }, enabled = !busy, label = { Text("비밀번호") },
                        singleLine = true, visualTransformation = PasswordVisualTransformation(),
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password), modifier = Modifier.fillMaxWidth())
                    Button(enabled = !busy && (!canUnlock || (email.isNotBlank() && password.isNotEmpty())),
                        modifier = Modifier.fillMaxWidth(), onClick = {
                            if (!canUnlock) {
                                error = null; showLockSetup = true
                                return@Button
                            }
                            busy = true; error = null
                            val submittedPassword = password; password = ""
                            scope.launch {
                                try { repository.login(email, submittedPassword); unlock(state.credentialOnly) }
                                catch (cause: Throwable) { failure(cause) }
                            }
                        }) { Text(if (busy) "로그인 확인 중…" else if (!canUnlock) "휴대폰 잠금 설정하고 계속" else "로그인 후 휴대폰 인증") }
                    TextButton(onClick = { context.startActivity(Intent(Intent.ACTION_VIEW,
                        Uri.parse("https://nasawon0-beep.github.io/insurance-ai-updates/account/"))) }) { Text("회원가입 · 비밀번호 찾기") }
                } else {
                    Button(enabled = !busy, modifier = Modifier.fillMaxWidth(), onClick = {
                        if (!canUnlock) { error = null; showLockSetup = true }
                        else { busy = true; error = null; unlock(state.credentialOnly) }
                    }) { Text(if (busy) "확인 중…" else if (!canUnlock) "휴대폰 잠금 설정하고 계속"
                        else if (state.credentialOnly) "휴대폰 잠금으로 열기" else "인증하고 열기") }
                    if (!state.credentialOnly && availability.deviceCredentialReady) {
                        OutlinedButton(enabled = !busy, modifier = Modifier.fillMaxWidth(), onClick = { busy = true; error = null; unlock(true) }) {
                            Text("PIN·패턴·비밀번호 사용")
                        }
                    }
                    TextButton(enabled = !busy, onClick = { showPasswordLogin = true; error = null }) { Text("다른 계정으로 로그인") }
                }
                Row { Checkbox(state.credentialOnly, onCheckedChange = { repository.preferCredential(it) }, enabled = !busy)
                    Text("생체 인증 대신 휴대폰 PIN·패턴 사용", Modifier.padding(top = 12.dp)) }
                Text(availability.message, style = MaterialTheme.typography.bodySmall)
                TextButton(onClick = onSecuritySettings, enabled = !busy) { Text("휴대폰 잠금 설정 열기") }
                error?.let { Text(it, color = MaterialTheme.colorScheme.error) }
                Text("비밀번호는 계정 확인에만 사용합니다. 고객 자료는 기기에 암호화되어 저장됩니다.", style = MaterialTheme.typography.bodySmall)
                TextButton(onClick = { context.startActivity(Intent(Intent.ACTION_VIEW,
                    Uri.parse("https://nasawon0-beep.github.io/insurance-ai-updates/privacy/"))) }) { Text("개인정보 처리방침") }
            }
        }
    }
    if (showLockSetup) DeviceLockSetupDialog(
        onDismiss = { showLockSetup = false },
        onSettings = { showLockSetup = false; onSecuritySettings() },
    )
    if (state.needsReset) AlertDialog(onDismissRequest = { if (!busy) repository.cancelReset() },
        title = { Text("이전 폰 자료를 정리할까요?") },
        text = { Text("다른 계정 또는 계정 확인 전의 자료가 있습니다. 새 계정으로 시작하면 이 폰의 고객 자료, 미전송 자료, PC 연결을 삭제합니다. PC에 저장된 원본은 유지됩니다.") },
        confirmButton = { TextButton(enabled = !busy, onClick = {
            busy = true
            authenticate(state.credentialOnly, { scope.launch {
                try { repository.confirmReset(clearLocalData); busy = false }
                catch (cause: Throwable) { failure(cause) }
            } }, { error = it; busy = false })
        }) { Text("폰 자료 정리 후 시작") } },
        dismissButton = { TextButton(enabled = !busy, onClick = { repository.cancelReset() }) { Text("취소") } })
    if (logoutConfirm) AlertDialog(onDismissRequest = { logoutConfirm = false }, title = { Text("로그아웃할까요?") },
        text = { Text("자동 동기화를 중단합니다. 폰 자료는 보관하며 같은 계정으로 다시 로그인해야 열 수 있습니다.") },
        confirmButton = { TextButton(onClick = {
            logoutConfirm = false
            authenticate(state.credentialOnly, {
                beforeLogout()
                scope.launch { try { repository.logout() } catch (cause: Throwable) { failure(cause) } }
            }, { error = it })
        }) { Text("로그아웃") } }, dismissButton = { TextButton(onClick = { logoutConfirm = false }) { Text("취소") } })
    if (state.ready && error != null) AlertDialog(onDismissRequest = { error = null }, title = { Text("계정 안내") },
        text = { Text(error!!) }, confirmButton = { TextButton(onClick = { error = null }) { Text("확인") } })
}

@Composable
fun AccountSettingsCard() {
    val account = LocalAccountActions.current ?: return
    OutlinedCard(Modifier.fillMaxWidth()) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text("로그인 계정", style = MaterialTheme.typography.titleMedium)
            Text(account.email)
            Text("PC도 이 계정으로 로그인해야 연결할 수 있습니다.")
            Row { Switch(account.credentialOnly, account.preference); Text("휴대폰 PIN·패턴으로 잠금 해제", Modifier.padding(8.dp)) }
            TextButton(onClick = account.logout) { Text("로그아웃 · 계정 변경") }
        }
    }
}
