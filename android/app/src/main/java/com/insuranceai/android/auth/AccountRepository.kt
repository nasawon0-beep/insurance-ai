package com.insuranceai.android.auth

import android.content.Context
import com.insuranceai.android.data.local.AppDatabase
import com.insuranceai.android.sync.SyncTokenCipher
import com.insuranceai.android.sync.SyncRunGate
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import org.json.JSONObject

data class AccountUiState(val ready: Boolean = false, val saved: Boolean = false,
    val email: String = "", val needsReset: Boolean = false, val credentialOnly: Boolean = false)

class AccountRepository(context: Context, private val cipher: SyncTokenCipher,
    private val gate: SyncRunGate, private val central: CentralAccountService = CentralAccountClient()) {
    private val appContext = context.applicationContext
    private val prefs = appContext.getSharedPreferences("central_account", Context.MODE_PRIVATE)
    private val mutex = Mutex()
    private val mutableState = MutableStateFlow(AccountUiState(saved = prefs.getBoolean("has_session", false),
        credentialOnly = prefs.getBoolean("credential_only", false)))
    val state = mutableState.asStateFlow()
    @Volatile private var current: CentralSession? = null
    private val generation = java.util.concurrent.atomic.AtomicLong()
    private var pending: CentralSession? = null

    fun isReady(): Boolean {
        val session = current ?: return false
        val now = System.currentTimeMillis()/1000
        return mutableState.value.ready && now >= session.issuedAt && now < session.expiresAt
    }
    fun requireReady() { if (!isReady()) { lock(); throw AccountLoginRequired() } }
    fun activeGeneration(): Long? = if (isReady()) generation.get() else null
    fun lock() { generation.incrementAndGet(); current = null; mutableState.value = mutableState.value.copy(ready = false) }
    fun preferCredential(value: Boolean) {
        check(prefs.edit().putBoolean("credential_only", value).commit())
        mutableState.value = mutableState.value.copy(credentialOnly = value)
    }

    suspend fun login(email: String, password: String) = mutex.withLock {
        pending = null
        pending = central.login(email, password)
    }
    fun cancelPendingLogin() { pending = null }

    // Invoked only after a successful OS device-authentication callback.
    suspend fun unlock() = mutex.withLock {
        val record = loadRecord()
        val existing = record?.optJSONObject("session")?.let(CentralSession::decode)
        val candidate = try {
            pending?.let { central.validate(it, allowOffline = false) }
                ?: existing?.let { central.validate(it, allowOffline = true) } ?: throw AccountLoginRequired()
        } catch (error: AccountLoginRequired) {
            pending = null
            record?.remove("session"); store(record, false); lock()
            mutableState.value = mutableState.value.copy(saved = false)
            throw error
        }
        val oldOwner = record?.optString("subject")?.takeIf { it.isNotBlank() }
        val unownedData = oldOwner == null && appContext.getDatabasePath(AppDatabase.DB_NAME).exists()
        if (prefs.getBoolean("reset_pending", false) || unownedData || (oldOwner != null && oldOwner != candidate.identity.subject)) {
            pending = candidate
            mutableState.value = mutableState.value.copy(ready = false, needsReset = true)
        } else activate(candidate)
    }

    suspend fun confirmReset(clearLocalData: suspend () -> Unit) {
        val candidate = mutex.withLock {
            val candidate = pending ?: throw AccountLoginRequired()
            lock()
            check(prefs.edit().putBoolean("reset_pending", true).commit())
            candidate
        }
        clearLocalData() // serialized with all pairing, recovery and synchronization operations
        mutex.withLock {
            check(pending === candidate) { "계정 변경을 다시 확인해 주세요." }
            activate(candidate)
        }
    }

    fun cancelReset() {
        pending = null
        mutableState.value = mutableState.value.copy(needsReset = false)
    }

    suspend fun logout() {
        lock()
        gate.run {
        mutex.withLock {
            lock()
            val record = loadRecord()
            record?.remove("session")
            store(record, hasSession = false)
            pending = null
            mutableState.value = AccountUiState(credentialOnly = mutableState.value.credentialOnly)
        }
        }
    }

    suspend fun proof(): String = mutex.withLock {
        requireReady()
        val previous = current ?: throw AccountLoginRequired()
        val refreshed = try { central.validate(previous, allowOffline = false) }
        catch (error: AccountLoginRequired) {
            val record = loadRecord(); record?.remove("session"); store(record, false)
            lock(); mutableState.value = mutableState.value.copy(saved = false)
            throw error
        }
        // A screen lock may have occurred while the network request was in flight.
        requireReady()
        if (current?.identity != refreshed.identity) throw AccountLoginRequired()
        saveSession(refreshed)
        current = refreshed
        refreshed.accessToken
    }

    fun verifyPcResponse(body: JSONObject) {
        requireReady()
        val identity = current!!.identity
        check(body.optInt("account_binding_version") == 1 && body.optString("account_issuer") == identity.issuer &&
            body.optString("account_subject") == identity.subject) { "PC 계정 확인에 실패했습니다. PC 프로그램을 업데이트하고 같은 계정으로 로그인해 주세요." }
    }

    private fun activate(session: CentralSession) {
        saveSession(session)
        generation.incrementAndGet()
        current = session; pending = null
        mutableState.value = mutableState.value.copy(ready = true, saved = true, needsReset = false, email = session.email)
    }
    private fun saveSession(session: CentralSession) = store(JSONObject().put("issuer", session.identity.issuer)
        .put("subject", session.identity.subject).put("session", session.encode()), true)
    private fun loadRecord(): JSONObject? {
        val encoded = prefs.getString("record", null) ?: return null
        check(encoded.startsWith("enc:v1:")) { "계정 저장 정보 확인이 필요합니다." }
        return JSONObject(cipher.decrypt(encoded)).also {
            AccountIdentity(it.getString("issuer"), it.getString("subject"))
        }
    }
    private fun store(record: JSONObject?, hasSession: Boolean) {
        val encoded = record?.let { cipher.encrypt(it.toString()) }
        check(prefs.edit().putString("record", encoded).putBoolean("has_session", hasSession)
            .remove("reset_pending").commit()) { "계정 정보를 저장하지 못했습니다. 다시 시도해 주세요." }
    }
}
