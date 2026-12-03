package com.insuranceai.android.ui

import android.content.Context
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.unit.dp
import com.insuranceai.android.BuildConfig
import com.insuranceai.android.UpdateInfo
import kotlinx.coroutines.launch

internal enum class DisplayMode(val label: String) {
    SYSTEM("시스템 설정 따르기"), LIGHT("라이트 모드"), DARK("다크 모드");

    fun isDark(systemDark: Boolean): Boolean = when (this) {
        SYSTEM -> systemDark
        LIGHT -> false
        DARK -> true
    }
}

internal class DisplayPreferences(context: Context) {
    private val prefs = context.applicationContext.getSharedPreferences("appearance", Context.MODE_PRIVATE)
    fun load() = DisplayMode.entries.find { it.name == prefs.getString("mode", null) } ?: DisplayMode.SYSTEM
    fun save(value: DisplayMode) = prefs.edit().putString("mode", value.name).apply()
}

@Composable
internal fun AppSettingsDialog(mode: DisplayMode, onMode: (DisplayMode) -> Unit,
    checkVersion: suspend () -> UpdateInfo?, onDownload: (String) -> Unit, onClose: () -> Unit,
    storeBuild: Boolean = BuildConfig.APPLICATION_ID == "com.flowon.moadoom") {
    val scope = rememberCoroutineScope()
    var busy by remember { mutableStateOf(false) }
    var attempted by remember { mutableStateOf(false) }
    var published by remember { mutableStateOf<UpdateInfo?>(null) }
    AlertDialog(onDismissRequest = onClose, title = { Text("설정") },
        text = { Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState())) {
            Text("화면 모드", style = MaterialTheme.typography.titleMedium)
            Column(Modifier.selectableGroup()) {
                DisplayMode.entries.forEach { item ->
                    Row(Modifier.fillMaxWidth().heightIn(min = 48.dp)
                        .selectable(mode == item, role = Role.RadioButton) { onMode(item) },
                        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                        RadioButton(selected = mode == item, onClick = null)
                        Text(item.label)
                    }
                }
            }
            HorizontalDivider()
            Spacer(Modifier.height(12.dp))
            Text("앱 업데이트", style = MaterialTheme.typography.titleMedium)
            Text("현재 설치 버전 ${BuildConfig.VERSION_NAME} (빌드 ${BuildConfig.VERSION_CODE})")
            Spacer(Modifier.height(6.dp))
            if (storeBuild) {
                Text("정식 앱 업데이트는 원스토어에서 확인합니다.")
                OutlinedButton(onClick = { onDownload("onestore") }) { Text("원스토어에서 업데이트 확인") }
            } else {
            OutlinedButton(enabled = !busy, onClick = {
                busy = true
                scope.launch {
                    try { published = checkVersion(); attempted = true } finally { busy = false }
                }
            }) { Text(if (busy) "확인 중" else "업데이트 확인") }
            if (attempted && !busy) {
                val info = published
                if (info == null) Text("공식 배포 버전을 확인하지 못했습니다. 네트워크 연결 후 다시 시도해 주세요.")
                else {
                    Text("공식 배포 버전 ${info.version} (빌드 ${info.versionCode})")
                    when {
                        info.versionCode > BuildConfig.VERSION_CODE -> {
                            Text(info.changelog)
                            Button(onClick = { onDownload(info.downloadUrl) }) { Text("새 버전 다운로드") }
                        }
                        info.versionCode == BuildConfig.VERSION_CODE -> Text("최신 버전입니다.")
                        else -> Text("공식 배포판보다 높은 빌드가 설치되어 있습니다.")
                    }
                }
            }
            }
        } }, confirmButton = { TextButton(onClick = onClose) { Text("닫기") } })
}
