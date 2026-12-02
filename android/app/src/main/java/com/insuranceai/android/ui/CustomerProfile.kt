package com.insuranceai.android.ui

import androidx.compose.foundation.layout.*
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.outlined.ArrowBack
import androidx.compose.material3.*
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.insuranceai.android.data.CustomerEditableFields
import com.insuranceai.android.data.local.CustomerEntity

@Composable
internal fun ProfileBackButton(label: String, enabled: Boolean = true, back: () -> Unit) {
    FilledTonalButton(onClick = back, enabled = enabled, modifier = Modifier.heightIn(min = 48.dp)) {
        Icon(Icons.AutoMirrored.Outlined.ArrowBack, contentDescription = null, modifier = Modifier.size(20.dp))
        Spacer(Modifier.width(8.dp))
        Text(label)
    }
}

@Composable
internal fun ProfileSection(content: @Composable ColumnScope.() -> Unit) {
    MoaCard(Modifier.fillMaxWidth()) {
        Column(Modifier.fillMaxWidth().padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp), content = content)
    }
}

@Composable
private fun ProfileValue(label: String, value: String?) {
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.Top, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
        Text(label, Modifier.width(82.dp), style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
        Text(value?.takeIf(String::isNotBlank) ?: "미입력", Modifier.weight(1f), style = MaterialTheme.typography.bodyMedium)
    }
}

@Composable
internal fun CustomerProfileCard(c: CustomerEntity, fields: CustomerEditableFields?, numberAction: @Composable (String) -> Unit) {
    ProfileSection {
        Text("기본정보", style = MaterialTheme.typography.titleMedium)
        HorizontalDivider()
        ProfileValue("주소", if (fields == null) "인증 후 확인" else fields.address)
        ProfileValue("성별", when (c.gender?.trim()?.uppercase()) {
            "M", "MALE", "남" -> "남성"
            "F", "FEMALE", "여" -> "여성"
            else -> c.gender
        })
        ProfileValue("생년월일", c.birthDate?.let { if (c.birthDateEstimated == true) "$it (추정)" else it })
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            Text("주민등록번호", Modifier.width(82.dp), style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
            numberAction(c.id)
        }
        HorizontalDivider()
        ProfileValue("이메일", c.email)
        ProfileValue("직업", c.occupation)
        ProfileValue("최초 등록월", c.firstRegisteredYm ?: if (c.birthDateEstimated == null) "PC 동기화 후 확인" else null)
        ProfileValue("태그", if (fields == null) "인증 후 확인" else fields.tags)
        ProfileValue("메모", if (fields == null) "인증 후 확인" else fields.memo)
    }
}
