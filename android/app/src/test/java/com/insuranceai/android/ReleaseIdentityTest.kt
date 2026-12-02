package com.insuranceai.android

import org.junit.Assert.assertEquals
import org.junit.Test

class ReleaseIdentityTest {
    @Test
    fun customerProfileBuildHasMonotonicPackageVersion() {
        assertEquals("com.insuranceai.android", BuildConfig.APPLICATION_ID)
        assertEquals(20, BuildConfig.VERSION_CODE)
        assertEquals("1.0.0-phase20", BuildConfig.VERSION_NAME)
    }
}
