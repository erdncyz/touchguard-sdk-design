package com.touchguard.internal

import android.content.Context
import android.content.pm.PackageManager
import android.content.res.Configuration
import android.os.Build
import android.util.DisplayMetrics
import android.view.WindowManager
import com.touchguard.DeviceInfo
import com.touchguard.TouchGuardConfig
import java.util.Locale
import java.util.TimeZone

/**
 * Collects the reviewed device fields — and nothing adjacent to them.
 *
 * Read this file as the enforcement point for the privacy claim. There is no call here to
 * `TelephonyManager` (IMEI, IMSI, SIM serial, phone number), `WifiManager` (MAC, SSID),
 * `BluetoothAdapter`, `Settings.Secure.ANDROID_ID`, the advertising id, `Build.getSerial()`, or
 * any location API. The SDK declares no permissions, so most of those would fail anyway; the
 * point is that they are not attempted.
 *
 * Screen size is the one field detection genuinely cannot work without: every spatial threshold
 * is expressed in screen diagonals, so without the diagonal the spatial signals report
 * UNAVAILABLE rather than guess.
 */
internal class DeviceInfoProvider(private val context: Context) {

    /** Cached: none of this changes during a process lifetime except by configuration change. */
    @Volatile
    private var cached: DeviceInfo? = null

    fun deviceInfo(): DeviceInfo {
        cached?.let { return it }
        val info = build()
        cached = info
        return info
    }

    /** Called on configuration change, where screen dimensions can genuinely differ. */
    fun invalidate() {
        cached = null
    }

    /** Pixels, or null when unobtainable. Screen geometry for the engine comes from here. */
    fun screenSize(): Pair<Int, Int>? {
        val info = deviceInfo()
        val w = info.screenWidth ?: return null
        val h = info.screenHeight ?: return null
        if (w <= 0 || h <= 0) return null
        return w to h
    }

    private fun build(): DeviceInfo {
        val metrics = readMetrics()
        val app = readAppVersion()
        return DeviceInfo(
            platform = "android",
            manufacturer = Build.MANUFACTURER.takeIf { it.isNotBlank() },
            model = Build.MODEL.takeIf { it.isNotBlank() },
            osVersion = Build.VERSION.RELEASE?.takeIf { it.isNotBlank() },
            appVersion = app?.first,
            appBuild = app?.second,
            sdkVersion = TouchGuardConfig.SDK_VERSION,
            screenWidth = metrics?.first,
            screenHeight = metrics?.second,
            screenDensity = metrics?.third?.toDouble(),
            refreshRate = readRefreshRate(),
            locale = runCatching { Locale.getDefault().toLanguageTag() }.getOrNull(),
            timezone = runCatching { TimeZone.getDefault().id }.getOrNull(),
            deviceClass = readDeviceClass(),
            isEmulator = looksLikeEmulator(),
        )
    }

    /** Width, height, density. Real screen size, so it is stable across activities and dialogs. */
    private fun readMetrics(): Triple<Int, Int, Float>? = runCatching {
        val wm = context.getSystemService(Context.WINDOW_SERVICE) as? WindowManager
            ?: return@runCatching null
        val density = context.resources.displayMetrics.density
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            val bounds = wm.currentWindowMetrics.bounds
            Triple(bounds.width(), bounds.height(), density)
        } else {
            @Suppress("DEPRECATION")
            val display = wm.defaultDisplay ?: return@runCatching null
            val dm = DisplayMetrics()
            @Suppress("DEPRECATION")
            display.getRealMetrics(dm)
            Triple(dm.widthPixels, dm.heightPixels, density)
        }
    }.getOrNull()

    private fun readRefreshRate(): Double? = runCatching {
        val wm = context.getSystemService(Context.WINDOW_SERVICE) as? WindowManager
            ?: return@runCatching null
        @Suppress("DEPRECATION")
        wm.defaultDisplay?.refreshRate?.toDouble()
    }.getOrNull()

    private fun readAppVersion(): Pair<String?, String?>? = runCatching {
        val pm = context.packageManager ?: return@runCatching null
        @Suppress("DEPRECATION")
        val pkg = pm.getPackageInfo(context.packageName, 0)
        val build = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
            pkg.longVersionCode.toString()
        } else {
            @Suppress("DEPRECATION")
            pkg.versionCode.toString()
        }
        pkg.versionName to build
    }.getOrElse { e ->
        if (e is PackageManager.NameNotFoundException) null else null
    }

    private fun readDeviceClass(): String? = runCatching {
        val config = context.resources.configuration
        when {
            config.uiMode and Configuration.UI_MODE_TYPE_MASK ==
                Configuration.UI_MODE_TYPE_TELEVISION -> "tv"
            config.smallestScreenWidthDp >= 600 -> "tablet"
            else -> "phone"
        }
    }.getOrNull()

    /**
     * Best-effort emulator detection from build fingerprints.
     *
     * Recorded as **context only**. It never contributes to the automation score, and this is a
     * product decision rather than a technical limitation: developers, QA engineers and people
     * using Android-on-desktop products all legitimately run in emulators. Flagging them would be
     * a false positive by construction — and any bot author capable of writing an input injector
     * can also patch these strings, so it would be a false positive that bought nothing.
     */
    private fun looksLikeEmulator(): Boolean = runCatching {
        val fingerprint = Build.FINGERPRINT ?: ""
        val model = Build.MODEL ?: ""
        val product = Build.PRODUCT ?: ""
        val hardware = Build.HARDWARE ?: ""
        val brand = Build.BRAND ?: ""
        fingerprint.startsWith("generic") ||
            fingerprint.startsWith("unknown") ||
            fingerprint.contains("emulator", ignoreCase = true) ||
            model.contains("google_sdk") ||
            model.contains("Emulator") ||
            model.contains("Android SDK built for") ||
            product.contains("sdk_gphone") ||
            product == "google_sdk" ||
            product == "sdk" ||
            hardware.contains("goldfish") ||
            hardware.contains("ranchu") ||
            hardware.contains("vbox") ||
            (brand.startsWith("generic") && Build.DEVICE.startsWith("generic"))
    }.getOrDefault(false)
}
