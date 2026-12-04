package com.insuranceai.android.auth

import kotlinx.coroutines.runBlocking
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

/** Provider contract includes legacy 12-character opaque refresh tokens. */
class CentralAccountTokenCompatibilityTest {
    private val subject = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    private val access = "synthetic-access-token-for-contract-tests"
    private val refresh = "abc123def456"
    private val now = 1_800_000_000L
    private fun user() = JSONObject().put("id", subject).put("email", "qa@example.invalid")
        .put("email_confirmed_at", "2026-01-01")
    private fun tokens(value: Any = refresh) = JSONObject().put("access_token", access)
        .put("refresh_token", value).put("expires_in", 3600)

    @Test fun loginAcceptsLegacyTwelveCharacterRefreshTokenAfterServerVerification() = runBlocking {
        val calls = mutableListOf<String>()
        val client = CentralAccountClient({ path, _, token ->
            calls += path
            if (path == "/user") { assertEquals(access, token); user() }
            else tokens().put("user", JSONObject().put("id", "untrusted-response-profile"))
        }, { now })
        val session = client.login("qa@example.invalid", "synthetic-password")
        assertEquals(refresh, session.refreshToken)
        assertEquals(subject, session.identity.subject)
        assertEquals(listOf("/token?grant_type=password", "/user"), calls)
    }

    @Test fun expiredSessionRotatesLegacyRefreshTokenAndRevalidatesTheSameAccount() = runBlocking {
        val rotated = "xyz987uvw654"
        val calls = mutableListOf<String>()
        val client = CentralAccountClient({ path, body, token ->
            calls += path
            if (path == "/user") { assertEquals(access, token); user() }
            else { assertEquals(refresh, body!!.getString("refresh_token")); tokens(rotated) }
        }, { now })
        val previous = CentralSession(AccountIdentity(CENTRAL_ISSUER, subject), "qa@example.invalid", access, refresh, now - 1)
        val renewed = client.validate(previous, false)
        assertEquals(rotated, renewed.refreshToken)
        assertEquals(previous.identity, renewed.identity)
        assertEquals(listOf("/token?grant_type=refresh_token", "/user"), calls)
    }

    @Test fun refreshTokenIsOpaqueAndPreservedWithoutTrimmingOrReencoding() = runBlocking {
        for (value in listOf(refresh, "opaque-fixture-token_22", "v1.synthetic.future.token-format")) {
            val client = CentralAccountClient({ path, _, _ -> if (path == "/user") user() else tokens(value) }, { now })
            assertEquals(value, client.login("qa@example.invalid", "fixture").refreshToken)
        }
    }

    @Test fun malformedTokenResponseIsNotMisreportedAsWrongCredentials() = runBlocking {
        for (bad in listOf<Any>("", " ", "token\nline", "x".repeat(16385), JSONObject.NULL, 12, JSONObject())) {
            var userRequested = false
            val client = CentralAccountClient({ path, _, _ ->
                if (path == "/user") { userRequested = true; user() } else tokens(bad)
            }, { now })
            try { client.login("qa@example.invalid", "fixture"); fail("Malformed response accepted") }
            catch (expected: AccountResponseInvalid) { assertFalse(expected.message!!.contains(bad.toString().takeIf { it.length > 20 } ?: "not-in-message")) }
            assertFalse(userRequested)
        }
    }

    @Test fun twelveCharacterRefreshTokenDoesNotBypassServerRejection() = runBlocking {
        val client = CentralAccountClient({ path, _, _ -> if (path == "/user") throw AccountLoginRequired() else tokens() }, { now })
        try { client.login("qa@example.invalid", "fixture"); fail() } catch (_: AccountLoginRequired) { }
    }

    @Test fun twelveCharacterRefreshTokenDoesNotBypassEmailConfirmation() = runBlocking {
        val client = CentralAccountClient({ path, _, _ -> if (path == "/user") user().put("email_confirmed_at", JSONObject.NULL) else tokens() }, { now })
        try { client.login("qa@example.invalid", "fixture"); fail() } catch (_: AccountLoginRequired) { }
    }

    @Test fun legacyRefreshRotationCannotSwitchTheAccount() = runBlocking {
        val client = CentralAccountClient({ path, _, _ -> if (path == "/user") user().put("id", "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb") else tokens() }, { now })
        val previous = CentralSession(AccountIdentity(CENTRAL_ISSUER, subject), "qa@example.invalid", access, refresh, now - 1)
        try { client.validate(previous, false); fail() } catch (_: AccountLoginRequired) { }
    }
}
