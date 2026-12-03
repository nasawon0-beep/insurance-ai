package com.insuranceai.android.ui

import android.app.Activity
import android.content.Intent
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.platform.LocalContext
import com.insuranceai.android.security.ProfileAuthenticationActivity
import kotlinx.coroutines.CancellableContinuation
import kotlinx.coroutines.suspendCancellableCoroutine
import java.util.UUID
import kotlin.coroutines.resume
import kotlin.coroutines.resumeWithException

private class PendingProfileAuthentication {
    var id: String? = null
    var continuation: CancellableContinuation<String>? = null
}

@Composable
internal fun rememberProfileAuthentication(): suspend (String, String, Boolean) -> String {
    val context = LocalContext.current
    val pending = remember { PendingProfileAuthentication() }
    val launcher = rememberLauncherForActivityResult(ActivityResultContracts.StartActivityForResult()) { result ->
        val response = result.data
        // A cancelled old request must never complete a later request.
        if (response == null || response.getStringExtra("requestId") == pending.id) {
            val continuation = pending.continuation
            pending.continuation = null
            pending.id = null
            if (continuation?.isActive == true) {
                val signature = response?.getStringExtra("signature")
                if (result.resultCode == Activity.RESULT_OK && !signature.isNullOrBlank()) continuation.resume(signature)
                else continuation.resumeWithException(SecurityException(response?.getStringExtra("error") ?: "인증을 취소했습니다."))
            }
        }
    }
    return { publicKey, challenge, credentialOnly ->
        suspendCancellableCoroutine { continuation ->
            check(pending.continuation == null)
            val id = UUID.randomUUID().toString()
            pending.id = id
            pending.continuation = continuation
            continuation.invokeOnCancellation {
                if (pending.id == id) { pending.id = null; pending.continuation = null }
            }
            try {
                launcher.launch(Intent(context, ProfileAuthenticationActivity::class.java)
                    .putExtra("requestId", id).putExtra("publicKey", publicKey)
                    .putExtra("challenge", challenge).putExtra("credentialOnly", credentialOnly))
            } catch (error: Exception) {
                pending.id = null; pending.continuation = null
                if (continuation.isActive) continuation.resumeWithException(error)
            }
        }
    }
}
