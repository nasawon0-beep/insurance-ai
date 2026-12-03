package com.insuranceai.android.auth

import android.content.Context
import android.content.ContextWrapper
import android.content.SharedPreferences
import androidx.test.core.app.ApplicationProvider
import com.insuranceai.android.security.EncryptionService
import com.insuranceai.android.security.FixedCryptoKeyProvider
import com.insuranceai.android.sync.SyncRunGate
import kotlinx.coroutines.*
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.After
import org.junit.Test
import java.io.File
import java.util.UUID

class AccountIsolationInstrumentedTest {
    private val base = ApplicationProvider.getApplicationContext<Context>()
    private val prefix = "qa-account-${UUID.randomUUID()}"
    private val fixtureDb = File(base.cacheDir, "$prefix.db")
    private val context = object : ContextWrapper(base) {
        override fun getApplicationContext(): Context = this
        override fun getSharedPreferences(name: String, mode: Int): SharedPreferences = base.getSharedPreferences("$prefix-$name", mode)
        override fun getDatabasePath(name: String): File = fixtureDb
    }
    private val cipher = EncryptionService(FixedCryptoKeyProvider(ByteArray(32) { 1 }, ByteArray(32) { 2 }, ByteArray(32) { 3 }))
    private val gate = SyncRunGate()
    private val a = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    private val b = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
    private class Service(var subject: String) : CentralAccountService {
        var revoked = false
        var offline = false
        var started: CompletableDeferred<Unit>? = null
        var finish: CompletableDeferred<Unit>? = null
        override suspend fun login(email: String, password: String) = CentralSession(AccountIdentity(CENTRAL_ISSUER, subject), email,
            "synthetic-access-token-that-must-stay-encrypted", "synthetic-refresh-token-that-must-stay-encrypted", System.currentTimeMillis()/1000 + 3600)
        override suspend fun validate(session: CentralSession, allowOffline: Boolean): CentralSession {
            started?.complete(Unit); finish?.await()
            if (revoked) throw AccountLoginRequired()
            if (offline) throw AccountNetworkUnavailable()
            return session
        }
    }
    private val service = Service(a)
    private fun repo() = AccountRepository(context, cipher, gate, service)
    private suspend fun enter(repo: AccountRepository, email: String = "qa@example.invalid") {
        repo.login(email, "synthetic-password"); repo.unlock()
    }
    @After fun clean() { base.deleteSharedPreferences("$prefix-central_account"); fixtureDb.delete() }

    @Test fun passwordLoginAloneNeverUnlocksOrPersistsCredentials() = runBlocking {
        val repo = repo(); repo.login("qa@example.invalid", "synthetic-password")
        assertFalse(repo.isReady()); assertFalse(repo.state.value.saved)
        assertTrue(context.getSharedPreferences("central_account",0).all.isEmpty())
        repo.unlock(); assertTrue(repo.isReady())
        val stored = context.getSharedPreferences("central_account",0).getString("record", "")!!
        assertTrue(stored.startsWith("enc:v1:")); assertFalse(stored.contains("synthetic")); assertFalse(stored.contains(a))
    }
    @Test fun logoutAndSameAccountKeepOwnedDataLockedUntilAuthentication() = runBlocking {
        val first=repo(); enter(first); fixtureDb.writeText("PRIVATE A")
        val generation=first.activeGeneration(); assertNotNull(generation)
        first.logout(); assertFalse(first.isReady()); assertFalse(first.state.value.saved)
        assertNull(first.activeGeneration())
        enter(first); assertNotEquals(generation,first.activeGeneration()); first.logout()
        val next=repo(); enter(next)
        assertTrue(next.isReady()); assertFalse(next.state.value.needsReset); assertEquals("PRIVATE A",fixtureDb.readText())
    }
    @Test fun differentAccountRequiresExplicitCleanupAndCancellationPreservesData() = runBlocking {
        val first=repo(); enter(first); fixtureDb.writeText("PRIVATE A"); first.logout()
        service.subject=b
        val second=repo(); enter(second)
        assertFalse(second.isReady()); assertTrue(second.state.value.needsReset)
        second.cancelReset(); assertFalse(second.isReady()); assertEquals("PRIVATE A",fixtureDb.readText())
        enter(second); second.confirmReset { fixtureDb.writeText("") }
        assertTrue(second.isReady()); assertEquals("",fixtureDb.readText())
        second.verifyPcResponse(JSONObject().put("account_binding_version",1).put("account_issuer",CENTRAL_ISSUER).put("account_subject",b))
        try { second.verifyPcResponse(JSONObject().put("account_binding_version",1).put("account_issuer",CENTRAL_ISSUER).put("account_subject",a)); fail("cross-account accepted") }
        catch (_: IllegalStateException) { }
    }
    @Test fun legacyDataAndInterruptedCleanupRemainBlockedAfterRestart() = runBlocking {
        fixtureDb.writeText("UNOWNED")
        val first=repo(); enter(first)
        assertTrue(first.state.value.needsReset)
        try { first.confirmReset { throw IllegalStateException("fixture reset failed") }; fail() } catch (_: IllegalStateException) { }
        assertFalse(first.isReady()); assertEquals("UNOWNED",fixtureDb.readText())
        val restarted=repo(); enter(restarted)
        assertTrue(restarted.state.value.needsReset)
        restarted.confirmReset { fixtureDb.writeText("") }; assertTrue(restarted.isReady())
    }
    @Test fun revokedAccountCannotUseQuickUnlockAndNetworkFailureKeepsSavedCredentials() = runBlocking {
        val first=repo(); enter(first); first.lock()
        service.offline=true
        try { first.unlock(); fail() } catch (_: AccountNetworkUnavailable) { }
        assertFalse(first.isReady()); assertTrue(first.state.value.saved)
        service.offline=false; service.revoked=true
        try { first.unlock(); fail() } catch (_: AccountLoginRequired) { }
        assertFalse(first.isReady()); assertFalse(first.state.value.saved)
        assertFalse(repo().state.value.saved)
    }
    @Test fun lockDuringCentralCheckCannotReenableSync() = runBlocking {
        val account=repo(); enter(account)
        service.started=CompletableDeferred(); service.finish=CompletableDeferred()
        val proof=async { try { account.proof(); false } catch (_: AccountLoginRequired) { true } }
        service.started!!.await(); account.lock(); service.finish!!.complete(Unit)
        assertTrue(proof.await()); assertFalse(account.isReady())
    }
    @Test fun logoutWaitsForSyncGateAndPreventsLaterWork() = runBlocking {
        val account=repo(); enter(account)
        val started=CompletableDeferred<Unit>(); val finish=CompletableDeferred<Unit>()
        val sync=launch { gate.run { account.requireReady(); started.complete(Unit); finish.await() } }
        started.await(); account.lock()
        val logout=launch { account.logout() }
        yield(); assertFalse(logout.isCompleted)
        finish.complete(Unit); sync.join(); logout.join()
        try { gate.run { account.requireReady() }; fail("signed-out sync allowed") } catch (_: AccountLoginRequired) { }
    }
}
