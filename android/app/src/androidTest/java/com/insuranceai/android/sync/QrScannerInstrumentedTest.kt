package com.insuranceai.android.sync

import android.Manifest
import android.app.Activity
import android.content.Intent
import androidx.test.core.app.ActivityScenario
import androidx.test.platform.app.InstrumentationRegistry
import com.google.zxing.BarcodeFormat
import com.google.zxing.MultiFormatWriter
import com.google.zxing.RGBLuminanceSource
import com.google.zxing.client.android.Intents
import com.journeyapps.barcodescanner.*
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicReference

class QrScannerInstrumentedTest {
    @Test fun actualScannerOpensCameraPreview() {
        val instrumentation = InstrumentationRegistry.getInstrumentation()
        val context = instrumentation.targetContext
        instrumentation.uiAutomation.grantRuntimePermission(context.packageName, Manifest.permission.CAMERA)
        val started = CountDownLatch(1)
        val error = AtomicReference<Exception?>()
        val intent = ScanOptions().setDesiredBarcodeFormats(ScanOptions.QR_CODE)
            .setBeepEnabled(false).setOrientationLocked(false).createScanIntent(context)
        ActivityScenario.launch<CaptureActivity>(intent).use { scenario ->
            scenario.onActivity { activity ->
                val view = activity.findViewById<DecoratedBarcodeView>(com.google.zxing.client.android.R.id.zxing_barcode_scanner).barcodeView
                view.addStateListener(object : CameraPreview.StateListener {
                    override fun previewSized() = Unit
                    override fun previewStarted() { started.countDown() }
                    override fun previewStopped() = Unit
                    override fun cameraClosed() = Unit
                    override fun cameraError(e: Exception) { error.set(e); started.countDown() }
                })
                if (view.isPreviewActive) started.countDown()
            }
            assertTrue("Camera preview did not start", started.await(20, TimeUnit.SECONDS))
            assertNull("Camera failed", error.get())
        }
    }

    @Test fun pcQrImageDecodesThroughScannerContractAndInviteValidation() {
        val now = System.currentTimeMillis() / 1000
        val payload = JSONObject().put("t", "moadoom-pair").put("v", 1)
            .put("u", "https://192.168.0.2:18443").put("f", "a".repeat(64))
            .put("c", "123456").put("e", now + 300).put("i", "b".repeat(32)).toString()
        val matrix = MultiFormatWriter().encode(payload, BarcodeFormat.QR_CODE, 600, 600)
        val pixels = IntArray(600 * 600) { i -> if (matrix[i % 600, i / 600]) 0xff000000.toInt() else 0xffffffff.toInt() }
        val decoded = DefaultDecoderFactory(listOf(BarcodeFormat.QR_CODE)).createDecoder(emptyMap<com.google.zxing.DecodeHintType, Any>())
            .decode(RGBLuminanceSource(600, 600, pixels))
        assertNotNull(decoded)
        val result = ScanContract().parseResult(Activity.RESULT_OK, Intent()
            .putExtra(Intents.Scan.RESULT, decoded.text).putExtra(Intents.Scan.RESULT_FORMAT, "QR_CODE"))
        val outcome = qrScanOutcome(result.contents, now)
        assertTrue(outcome is QrScanOutcome.Confirm)
        assertEquals("https://192.168.0.2:18443", (outcome as QrScanOutcome.Confirm).invite.endpoint)
        assertTrue(qrScanOutcome(result.contents, now + 400) is QrScanOutcome.Message)
    }
}
