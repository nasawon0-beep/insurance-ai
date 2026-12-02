package com.insuranceai.android.data.local

import androidx.room.testing.MigrationTestHelper
import androidx.sqlite.db.framework.FrameworkSQLiteOpenHelperFactory
import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Rule
import org.junit.Test

class CustomerProfileMigrationTest {
    @get:Rule val helper = MigrationTestHelper(InstrumentationRegistry.getInstrumentation(),
        AppDatabase::class.java, emptyList(), FrameworkSQLiteOpenHelperFactory())

    @Test fun addingProfileMetadataPreservesOfflineEditsAndCursor() {
        val name = "customer-profile-migration"
        helper.createDatabase(name, 4).apply {
            execSQL("INSERT INTO customers(id,name,addressEncrypted,createdAt,updatedAt,syncStatus) VALUES ('a','fixture','cipher','before','before',1)")
            execSQL("INSERT INTO sync_state(singletonId,cursor,familyBootstrapComplete) VALUES(1,42,1)")
            execSQL("INSERT INTO sync_outbox(operationId,entityType,entityId,baseJson,patchJson,deleted,createdAt,attemptCount) VALUES ('pending','customer','a','{}','{}',0,'before',0)")
            close()
        }
        helper.runMigrationsAndValidate(name, 5, true, *DatabaseMigrations.ALL).apply {
            query("SELECT addressEncrypted,birthDateEstimated,firstRegisteredYm FROM customers WHERE id='a'").use {
                check(it.moveToFirst() && it.getString(0) == "cipher" && it.isNull(1) && it.isNull(2))
            }
            query("SELECT cursor FROM sync_state").use { check(it.moveToFirst() && it.getInt(0) == 42) }
            query("SELECT operationId FROM sync_outbox").use { check(it.moveToFirst() && it.getString(0) == "pending") }
            close()
        }
    }
}
