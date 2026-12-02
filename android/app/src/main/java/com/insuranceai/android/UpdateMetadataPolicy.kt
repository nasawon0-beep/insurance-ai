package com.insuranceai.android

import org.json.JSONObject
import java.net.URI

/** Metadata is untrusted; only increasing integer versionCode can offer an update. */
internal object UpdateMetadataPolicy {
    const val ENDPOINT = "https://nasawon0-beep.github.io/insurance-ai-updates/api/android.json"
    const val MAX_BYTES = 65536

    fun allowedDownload(url: String): Boolean = runCatching {
        val uri = URI(url)
        uri.scheme == "https" && uri.host == "github.com" && uri.port == -1 &&
            uri.rawUserInfo == null && uri.rawQuery == null && uri.rawFragment == null &&
            Regex("^/nasawon0-beep/insurance-ai/releases/download/[A-Za-z0-9._-]+/[A-Za-z0-9._-]+\\.apk$").matches(uri.rawPath ?: "") &&
            !uri.rawPath.contains("/untagged-")
    }.getOrDefault(false)

    fun parse(text: String, currentCode: Int): UpdateInfo? =
        published(text)?.takeIf { it.versionCode > currentCode }

    fun published(text: String): UpdateInfo? = runCatching {
        require(text.toByteArray(Charsets.UTF_8).size <= MAX_BYTES)
        val json = JSONObject(text)
        val raw = json.get("versionCode")
        require(raw is Int || raw is Long)
        val code = (raw as Number).toLong()
        require(code in 1..Int.MAX_VALUE.toLong())
        val version = json.getString("versionName")
        require(version.length in 1..80 && version.none { it.isISOControl() })
        val url = json.getString("downloadUrl")
        require(allowedDownload(url))
        val digest = json.getJSONObject("checksum").getString("sha256")
        require(Regex("^[a-fA-F0-9]{64}$").matches(digest))
        val changes = json.optJSONArray("changes")
        val notes = (0 until minOf(changes?.length() ?: 0, 6)).mapNotNull { index ->
            (changes?.opt(index) as? String)?.trim()?.takeIf { it.isNotEmpty() }?.take(200)
        }.joinToString("\n") { "• $it" }
        UpdateInfo(version, url, notes.ifBlank { "다운로드한 APK를 열어 업데이트할 수 있습니다." }, false, code.toInt())
    }.getOrNull()
}
