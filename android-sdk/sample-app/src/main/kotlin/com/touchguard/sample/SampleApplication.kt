package com.touchguard.sample

import android.app.Application
import com.touchguard.PrivacyMode
import com.touchguard.TouchGuard
import com.touchguard.TouchGuardConfig

/**
 * The whole integration, in two calls.
 *
 * `initialize` in `Application.onCreate` and `start()` once — after that no activity, fragment or
 * composable needs to know TouchGuard exists. Touch observation attaches itself through the
 * activity lifecycle.
 */
class SampleApplication : Application() {

    override fun onCreate() {
        super.onCreate()

        TouchGuard.initialize(
            this,
            TouchGuardConfig(
                privacyMode = PrivacyMode.STRICT,

                debugLogging = true,

                analysisMinIntervalMillis = 120,
            ),
        )
        TouchGuard.start()
    }
}
