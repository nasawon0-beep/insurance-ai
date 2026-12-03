package com.insuranceai.android.ui

import org.junit.Assert.*
import org.junit.Test

class ProfileReadErrorsTest {
    @Test fun expiredRevealNeverRequestsAnotherPcCode() {
        assertTrue(profileReadError(403, ProfileReadStage.ENROLL).contains("코드"))
        for (stage in listOf(ProfileReadStage.CHALLENGE, ProfileReadStage.AUTHENTICATE, ProfileReadStage.REVEAL)) {
            assertFalse(profileReadError(403, stage).contains("코드"))
            assertTrue(profileReadError(403, stage).contains("다시 인증"))
        }
    }
    @Test fun resetHoldAndDisconnectedDeviceHaveDifferentRecoveryActions() {
        assertTrue(profileReadError(409, ProfileReadStage.CHALLENGE).contains("동기화가 중지"))
        assertTrue(profileReadError(401, ProfileReadStage.CHALLENGE).contains("연결"))
        assertTrue(profileReadError(410, ProfileReadStage.REVEAL).contains("고객 목록"))
    }
}
