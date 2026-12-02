package com.insuranceai.android.sync

import org.json.JSONObject

/** A single live request stays bound to the same paired device and PC throughout. */
class ProfileReader(private val settings: SyncSettings, private val client: LanSyncClient) {
    fun session(): Session {
        check(settings.registrationState() == ConnectionRegistrationState.ACTIVE)
        return Session(checkNotNull(settings.load()))
    }

    inner class Session internal constructor(private val connection: SyncConnection) {
        suspend fun post(action: String, data: JSONObject): JSONObject {
            checkCurrent()
            val result = client.post(connection, "/v1/profile-read/$action", data)
            checkCurrent()
            return result
        }

        private fun checkCurrent() {
            check(settings.registrationState() == ConnectionRegistrationState.ACTIVE && settings.load() == connection)
        }
    }
}
