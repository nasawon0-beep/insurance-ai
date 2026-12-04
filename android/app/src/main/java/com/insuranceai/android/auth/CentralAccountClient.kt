package com.insuranceai.android.auth

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.io.IOException
import java.net.URL
import java.util.UUID
import javax.net.ssl.HttpsURLConnection

const val CENTRAL_ISSUER = "https://fhdushntttxbfwkxylhz.supabase.co/auth/v1"
private const val PUBLIC_CLIENT_KEY = "sb_publishable_UyNBq--K3G5NTgN2tfDPgg_Pwkr0Wk6"

data class AccountIdentity(val issuer: String, val subject: String) {
    init {
        require(issuer == CENTRAL_ISSUER)
        require(UUID.fromString(subject).toString() == subject)
    }
}

// Never include tokens in generated toString(), logs, or UI errors.
class CentralSession(val identity: AccountIdentity, val email: String,
    val accessToken: String, val refreshToken: String, val expiresAt: Long,
    val issuedAt: Long = System.currentTimeMillis()/1000) {
    fun encode() = JSONObject().put("issuer", identity.issuer).put("subject", identity.subject)
        .put("email", email).put("access", accessToken).put("refresh", refreshToken).put("expires", expiresAt).put("issued", issuedAt)
    companion object {
        fun decode(json: JSONObject) = CentralSession(AccountIdentity(json.getString("issuer"), json.getString("subject")),
            json.getString("email"), json.getString("access"), json.getString("refresh"), json.getLong("expires"), json.getLong("issued"))
    }
}

class AccountLoginRequired : SecurityException("계정 로그인이 필요합니다. 이메일과 비밀번호를 다시 확인해 주세요.")
class AccountNetworkUnavailable : IOException("계정 서버에 연결하지 못했습니다. 인터넷 연결을 확인해 주세요.")
class AccountResponseInvalid : IllegalStateException("계정 서버의 로그인 응답을 처리하지 못했습니다. 앱을 업데이트한 뒤 다시 시도해 주세요.")
class AccountConnectionException(message: String) : IllegalStateException(message)

interface CentralAccountService {
    suspend fun login(email: String, password: String): CentralSession
    suspend fun validate(session: CentralSession, allowOffline: Boolean): CentralSession
}

class CentralAccountClient(
    private val transport: (suspend (String, JSONObject?, String?) -> JSONObject)? = null,
    private val nowSeconds: () -> Long = { System.currentTimeMillis()/1000 },
) : CentralAccountService {
    override suspend fun login(email: String, password: String): CentralSession {
        require(email.trim().contains('@') && password.isNotEmpty()) { "이메일과 비밀번호를 입력해 주세요." }
        val body = request("/token?grant_type=password", JSONObject().put("email", email.trim()).put("password", password))
        return verifiedSession(body)
    }

    override suspend fun validate(session: CentralSession, allowOffline: Boolean): CentralSession {
        val now = nowSeconds()
        return try {
            if (session.expiresAt <= now + 60) {
                val refreshed = verifiedSession(request("/token?grant_type=refresh_token", JSONObject().put("refresh_token", session.refreshToken)))
                if (refreshed.identity != session.identity) throw AccountLoginRequired()
                refreshed
            } else {
                val user = request("/user", token = session.accessToken)
                verifyUser(user, session.identity)
                session
            }
        } catch (error: AccountNetworkUnavailable) {
            // A previously verified, still-unexpired authorization can open local data.
            // Registration/recovery always call with allowOffline=false.
            if (allowOffline && now >= session.issuedAt && session.expiresAt > now + 60) session else throw error
        }
    }

    private suspend fun verifiedSession(body: JSONObject): CentralSession {
        // Tokens are opaque provider-issued strings. Legacy Supabase refresh tokens are
        // 12 characters; imposing a JWT-like minimum rejects valid password logins.
        // The authenticated /user request below remains the source of account identity.
        val access = responseToken(body, "access_token")
        val refresh = responseToken(body, "refresh_token")
        val user = request("/user", token = access)
        val identity = AccountIdentity(CENTRAL_ISSUER, user.getString("id"))
        verifyUser(user, identity)
        val ttl = body.optLong("expires_in", 0).coerceIn(0, 86400)
        if (ttl < 60) throw AccountLoginRequired()
        return CentralSession(identity, user.getString("email"), access, refresh, nowSeconds() + ttl, nowSeconds())
    }

    private fun responseToken(body: JSONObject, field: String): String {
        val value = body.opt(field) as? String ?: throw AccountResponseInvalid()
        if (value.isEmpty() || value.length > 16384 || value.any { it.isWhitespace() || it.isISOControl() })
            throw AccountResponseInvalid()
        return value
    }

    private fun verifyUser(user: JSONObject, expected: AccountIdentity) {
        if (user.optString("id") != expected.subject || user.isNull("email_confirmed_at") || user.optString("email_confirmed_at").isBlank())
            throw AccountLoginRequired()
    }

    private suspend fun request(path: String, body: JSONObject? = null, token: String? = null): JSONObject = withContext(Dispatchers.IO) {
        transport?.let { return@withContext it(path, body, token) }
        val http = URL(CENTRAL_ISSUER + path).openConnection() as HttpsURLConnection
        try {
            http.instanceFollowRedirects = false
            http.connectTimeout = 8000; http.readTimeout = 12000
            http.requestMethod = if (body == null) "GET" else "POST"
            http.setRequestProperty("apikey", PUBLIC_CLIENT_KEY)
            http.setRequestProperty("Accept", "application/json")
            token?.let { http.setRequestProperty("Authorization", "Bearer $it") }
            if (body != null) {
                http.doOutput = true
                http.setRequestProperty("Content-Type", "application/json")
                http.outputStream.use { it.write(body.toString().toByteArray(Charsets.UTF_8)) }
            }
            when (http.responseCode) {
                in 200..299 -> {
                    val bytes = http.inputStream.use { it.readBytesBounded(65536) }
                    JSONObject(String(bytes, Charsets.UTF_8))
                }
                400, 401, 403, 422 -> throw AccountLoginRequired()
                429 -> error("로그인 시도가 많습니다. 잠시 후 다시 시도해 주세요.")
                else -> throw AccountNetworkUnavailable()
            }
        } catch (error: IOException) { throw AccountNetworkUnavailable() }
        finally { http.disconnect() }
    }
}

private fun java.io.InputStream.readBytesBounded(max: Int): ByteArray {
    val output = java.io.ByteArrayOutputStream()
    val buffer = ByteArray(4096)
    while (true) {
        val count = read(buffer); if (count < 0) break
        if (output.size() + count > max) throw IOException("response too large")
        output.write(buffer, 0, count)
    }
    return output.toByteArray()
}
