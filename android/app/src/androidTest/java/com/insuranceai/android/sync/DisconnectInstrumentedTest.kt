package com.insuranceai.android.sync

import android.content.Context
import androidx.room.Room
import androidx.test.core.app.ApplicationProvider
import com.insuranceai.android.data.local.*
import com.insuranceai.android.security.*
import kotlinx.coroutines.runBlocking
import org.junit.Assert.*
import org.junit.Test

class DisconnectInstrumentedTest {
    private class Store : SyncPreferenceStore {
        val values = mutableMapOf<String, String>()
        override fun getString(key: String) = values[key]
        override fun putStrings(values: Map<String, String>): Boolean { this.values.putAll(values); return true }
        override fun clear(): Boolean { values.clear(); return true }
    }
    private object Cipher : SyncTokenCipher {
        override fun verifyAvailable() = Unit
        override fun encrypt(plaintext: String) = plaintext
        override fun decrypt(ciphertext: String) = ciphertext
    }
    @Test fun disconnectPreservesDataAndNewPcPreparationClearsAllOldSyncState() = runBlocking {
        val db = Room.inMemoryDatabaseBuilder(ApplicationProvider.getApplicationContext<Context>(), AppDatabase::class.java).build()
        try {
            val store = Store()
            val settings = SyncSettings(store, Cipher)
            settings.save("https://192.0.2.1:18443", "a".repeat(64), "fixture-token")
            val repo = SyncRepository(db, EncryptionService(FixedCryptoKeyProvider(ByteArray(32){1}, ByteArray(32){2}, ByteArray(32){3}), AuthenticationGate()), settings)
            db.openHelper.writableDatabase.execSQL("INSERT INTO customers(id,name,createdAt,updatedAt,syncStatus) VALUES('old','fixture','now','now',1)")
            db.syncDao().enqueue(SyncOutboxEntity(entityType="customer",entityId="old",baseJson="{}",patchJson="{}"))
            db.syncDao().saveState(SyncStateEntity(cursor=900,lastSuccessAt="old-time",familyBootstrapComplete=true))
            db.syncDao().saveTombstoneAck(SyncTombstoneAckEntity(900))
            // Guard executes before any request to the unreachable fixture PC.
            try { repo.pairAndSave(PairingRequest("https://192.0.2.2:18443","b".repeat(64),"123456","new")); fail("active pairing overwritten") }
            catch (expected: IllegalStateException) { assertTrue(expected.message!!.contains("한 대")) }
            repo.disconnect()
            assertFalse(repo.syncOnce())
            assertEquals(1, db.syncDao().pending().size)
            assertEquals(900L, db.syncDao().state()!!.cursor)
            assertTrue(SyncSettings(store, Cipher).hasDetachedData())
            try { repo.pairAndSave(PairingRequest("https://192.0.2.2:18443","b".repeat(64),"123456","new")); fail("old data reused") }
            catch (expected: IllegalStateException) { assertTrue(expected.message!!.contains("정리")) }
            db.openHelper.writableDatabase.execSQL("CREATE TRIGGER fail_cleanup BEFORE DELETE ON customers BEGIN SELECT RAISE(ABORT, 'fixture failure'); END")
            try { repo.prepareNewPc(); fail("reset failure not reported") } catch (expected: android.database.SQLException) { }
            assertTrue(settings.hasDetachedData())
            assertFalse(repo.syncOnce())
            assertEquals(1, db.syncDao().pending().size)
            assertEquals(900L, db.syncDao().state()!!.cursor)
            db.openHelper.writableDatabase.execSQL("DROP TRIGGER fail_cleanup")
            repo.prepareNewPc()
            assertFalse(settings.hasDetachedData())
            assertNull(settings.load())
            assertNull(db.syncDao().state())
            assertTrue(db.syncDao().pending().isEmpty())
            assertTrue(db.syncDao().pendingTombstoneAcks().isEmpty())
            db.openHelper.readableDatabase.query("SELECT COUNT(*) FROM customers").use { it.moveToFirst(); assertEquals(0,it.getInt(0)) }
            repo.prepareNewPc() // idempotent retry after interrupted preparation
            assertFalse(repo.syncOnce())
        } finally { db.close() }
    }
}
