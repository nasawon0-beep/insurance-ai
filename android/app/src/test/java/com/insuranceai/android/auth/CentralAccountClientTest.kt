package com.insuranceai.android.auth

import kotlinx.coroutines.runBlocking
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class CentralAccountClientTest {
    private val subject = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    private val other = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
    private val now = 1_800_000_000L
    private fun user(id: String = subject) = JSONObject().put("id",id).put("email","qa@example.invalid").put("email_confirmed_at","2026-01-01")
    private fun tokens() = JSONObject().put("access_token","synthetic-access-token-for-unit-tests").put("refresh_token","synthetic-refresh-token-for-unit-tests").put("expires_in",3600)
    private fun saved(expires: Long = now + 3600, issued: Long = now - 60) = CentralSession(AccountIdentity(CENTRAL_ISSUER,subject),"qa@example.invalid",
        "synthetic-old-access-token","synthetic-old-refresh-token",expires,issued)

    @Test fun loginVerifiesUserInsteadOfTrustingTokenResponseProfile() = runBlocking {
        val calls=mutableListOf<String>()
        val client=CentralAccountClient({ path,body,token ->
            calls+=path
            if (body != null) {
                assertEquals("secret-fixture",body.getString("password")); assertNull(token)
                tokens().put("user", user(other))
            } else { assertNotNull(token); user() }
        }, { now })
        val session=client.login("qa@example.invalid","secret-fixture")
        assertEquals(listOf("/token?grant_type=password","/user"),calls)
        assertEquals(subject,session.identity.subject);assertEquals(now+3600,session.expiresAt)
        assertFalse(session.encode().toString().contains("secret-fixture"))
    }
    @Test fun refreshedTokenCannotChangeAccount() = runBlocking {
        val client=CentralAccountClient({ path,body,_ ->
            if (path.startsWith("/token")) { assertEquals("synthetic-old-refresh-token",body!!.getString("refresh_token"));tokens() }
            else user(other)
        }, { now })
        try { client.validate(saved(now-1),false); fail() } catch (_: AccountLoginRequired) { }
    }
    @Test fun unconfirmedEmailCannotStartSession() = runBlocking {
        val client=CentralAccountClient({ path,_,_ -> if(path=="/user") user().put("email_confirmed_at",JSONObject.NULL) else tokens() }, { now })
        try { client.login("qa@example.invalid","fixture"); fail() } catch (_: AccountLoginRequired) { }
    }
    @Test fun offlineLocalAccessRequiresUnexpiredPreviouslyVerifiedSession() = runBlocking {
        val client=CentralAccountClient({ _,_,_ -> throw AccountNetworkUnavailable() }, { now })
        val session=saved(); assertSame(session,client.validate(session,true))
        for (candidate in listOf(saved(now-1),saved(issued=now+100))) {
            try { client.validate(candidate,true); fail() } catch (_: AccountNetworkUnavailable) { }
        }
    }
    @Test fun pairingProofAlwaysRequiresOnlineAccountValidation() = runBlocking {
        val client=CentralAccountClient({ _,_,_ -> throw AccountNetworkUnavailable() }, { now })
        try { client.validate(saved(),false); fail() } catch (_: AccountNetworkUnavailable) { }
    }
    @Test fun revocationCannotFallBackToOfflineAccess() = runBlocking {
        val client=CentralAccountClient({ _,_,_ -> throw AccountLoginRequired() }, { now })
        try { client.validate(saved(),true); fail() } catch (_: AccountLoginRequired) { }
    }
    @Test fun accountIdentityRejectsUntrustedIssuerAndNonCanonicalSubject() {
        for ((issuer,id) in listOf("https://attacker.invalid/auth/v1" to subject,CENTRAL_ISSUER to "not-a-user")) {
            try { AccountIdentity(issuer,id);fail() } catch (_: IllegalArgumentException) { }
        }
    }
}
