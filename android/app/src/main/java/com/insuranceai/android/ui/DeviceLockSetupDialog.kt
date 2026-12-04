package com.insuranceai.android.ui

import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable

/** Enrollment is an explicit next step, never an authentication success. */
@Composable
fun DeviceLockSetupDialog(onDismiss: () -> Unit, onSettings: () -> Unit) {
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text("휴대폰 잠금 설정이 필요합니다") },
        text = { Text("고객 정보를 보호하려면 휴대폰에 PIN·패턴·비밀번호 중 하나를 설정해야 합니다. " +
            "‘잠금 설정 열기’를 눌러 설정한 뒤 모아둠으로 돌아와 로그인을 계속해 주세요. " +
            "설정을 취소하면 고객 자료는 열리지 않습니다.") },
        confirmButton = { TextButton(onClick = onSettings) { Text("잠금 설정 열기") } },
        dismissButton = { TextButton(onClick = onDismiss) { Text("나중에") } },
    )
}
