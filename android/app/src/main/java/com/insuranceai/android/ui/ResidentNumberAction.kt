package com.insuranceai.android.ui

import android.content.Context
import android.content.ContextWrapper
import androidx.compose.foundation.layout.Column
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.window.DialogProperties
import androidx.compose.ui.window.SecureFlagPolicy
import androidx.fragment.app.FragmentActivity
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.withResumed
import com.insuranceai.android.security.ProfileSigning
import com.insuranceai.android.sync.LanSyncHttpException
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull
import org.json.JSONObject

private tailrec fun Context.activity(): FragmentActivity? = when (this) {
    is FragmentActivity -> this
    is ContextWrapper -> baseContext.activity()
    else -> null
}

@Composable
internal fun ResidentNumberAction(customerId: String, model: CustomersModel) = key(customerId) {
    val activity = LocalContext.current.activity()
    val scope = rememberCoroutineScope()
    var task by remember { mutableStateOf<Job?>(null) }
    var number by remember { mutableStateOf<String?>(null) }
    var enrolling by remember { mutableStateOf(false) }
    var code by remember { mutableStateOf("") }
    var message by remember { mutableStateOf<String?>(null) }
    var busy by remember { mutableStateOf(false) }
    var systemPromptOpen by remember { mutableStateOf(false) }
    val secure = DialogProperties(securePolicy = SecureFlagPolicy.SecureOn)
    DisposableEffect(activity) {
        val observer = LifecycleEventObserver { _, event ->
            if (event == Lifecycle.Event.ON_PAUSE) number = null
            if (event == Lifecycle.Event.ON_STOP) {
                // A device-credential prompt can stop the host activity until the PIN screen closes.
                if (!systemPromptOpen) task?.cancel()
                enrolling = false
                code = ""
                message = null
            }
        }
        activity?.lifecycle?.addObserver(observer)
        onDispose { activity?.lifecycle?.removeObserver(observer) }
    }
    LaunchedEffect(number) {
        if (number != null) { delay(30_000); number = null }
    }
    fun read(enrollmentCode: String?) {
        if (busy || activity == null) return
        busy = true
        message = null
        enrolling = false
        code = ""
        task = scope.launch {
            try {
                val session = checkNotNull(model.profileReader).session()
                val (publicKey, signer) = ProfileSigning.prepare()
                if (enrollmentCode != null) session.post("enroll", JSONObject().put("key", publicKey).put("code", enrollmentCode))
                val body = JSONObject().put("customer_id", customerId).put("key", publicKey)
                val challenge = session.post("challenge", body).getString("challenge")
                systemPromptOpen = true
                val proof = try {
                    ProfileSigning.sign(activity, signer, challenge)
                } finally { systemPromptOpen = false }
                if (withTimeoutOrNull(2000) { activity.lifecycle.withResumed { true } } != true) return@launch
                val result = session.post("reveal", body.put("signature", proof))
                if (activity.lifecycle.currentState.isAtLeast(Lifecycle.State.RESUMED)) {
                    if (result.isNull("rrn")) message = "PC에 등록된 주민등록번호가 없습니다."
                    else {
                        val digits = result.getString("rrn").replace("-", "")
                        require(digits.matches(Regex("[0-9]{13}")))
                        number = digits.take(6) + "-" + digits.drop(6)
                    }
                }
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (error: LanSyncHttpException) {
                when (error.statusCode) {
                    428 -> enrolling = true
                    404 -> message = "연결된 PC의 모아둠을 주민번호 조회 지원 버전으로 업데이트해 주세요."
                    403 -> message = if (enrollmentCode == null) "조회 시간이 지났습니다. 다시 인증해 주세요." else "PC에서 새 등록 코드를 확인해 주세요."
                    429 -> message = "잠시 후 PC 등록 코드를 다시 확인해 주세요."
                    410 -> message = "PC에서 고객을 찾을 수 없습니다. 고객 목록을 동기화해 주세요."
                    else -> message = "PC의 연결 및 등록 상태를 확인해 주세요."
                }
            } catch (_: java.security.GeneralSecurityException) {
                message = "휴대폰의 화면 잠금과 생체 인증 설정을 확인해 주세요."
            } catch (_: SecurityException) {
                message = "재인증을 완료하지 않았습니다."
            } catch (_: Exception) {
                message = "등록된 PC와 같은 네트워크에 연결한 뒤 다시 시도해 주세요."
            } finally { busy = false }
        }
    }
    Column {
        OutlinedButton(onClick = { read(null) }, enabled = !busy) { Text(if (busy) "확인 중" else "인증 후 보기") }
        message?.let { Text(it, style = MaterialTheme.typography.bodySmall) }
    }
    if (enrolling) AlertDialog(
        onDismissRequest = { enrolling = false; code = "" }, properties = secure,
        title = { Text("이 휴대폰에서 처음 조회합니다") },
        text = { Column {
            Text("PC의 모바일 동기화 화면에서 새 페어링 코드를 발급해 입력하세요. 이후에는 본인 재인증만 필요합니다.")
            OutlinedTextField(code, { code = it.filter { c -> c in '0'..'9' }.take(6) }, singleLine = true, label = { Text("PC 등록 코드 6자리") })
        } }, confirmButton = { TextButton(onClick = { read(code) }, enabled = code.length == 6) { Text("등록하고 인증") } },
        dismissButton = { TextButton(onClick = { enrolling = false; code = "" }) { Text("취소") } },
    )
    number?.let { value -> AlertDialog(onDismissRequest = { number = null }, properties = secure,
        title = { Text("주민등록번호") }, text = { Text(value, style = MaterialTheme.typography.titleLarge) },
        confirmButton = { TextButton(onClick = { number = null }) { Text("닫기") } },
    ) }
}
