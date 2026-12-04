package com.insuranceai.android

import org.junit.Assert.assertEquals
import org.junit.Test

class ReleaseIdentityTest {
    @Test
    fun storePackageIsSeparateFromLegacyInstalledApp() {
        assertEquals("com.flowon.moadoom", BuildConfig.APPLICATION_ID)
        assertEquals(5, BuildConfig.VERSION_CODE)
        assertEquals("1.0.3", BuildConfig.VERSION_NAME)
    }
}
