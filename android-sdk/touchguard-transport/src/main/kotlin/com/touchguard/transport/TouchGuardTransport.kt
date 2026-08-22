package com.touchguard.transport

/**
 * # TouchGuardTransport
 *
 * A ready-made `TelemetryTransport` that signs reports and POSTs them to `POST /v1/results`, plus the
 * key handling that has to go with it.
 *
 * ## Why this is a separate artifact
 *
 * `:touchguard` itself still ships no HTTP client, no endpoint and no credential, and that is not an
 * omission — it is the reason the SDK can be dropped into an app without asking anyone to trust it
 * with a secret. The objection has always been to a transport that *carries* a credential, not to the
 * boilerplate of signing a request. Everything an integrator would otherwise hand-copy — the
 * envelope, the HMAC signing string, the 401-and-refresh dance, the rate gate — is here, while both
 * values that must not be compiled into an app remain arguments the host supplies:
 *
 * * the **base URL** comes from [HttpTelemetryTransport.Configuration], so this module names no server;
 * * the **ingest key** comes from an [IngestKeyProvider], which fetches it at runtime and never from a
 *   literal in the APK (§95).
 *
 * Depending on it is opt-in: an app that wants to stay fully offline depends on `:touchguard` alone
 * and none of this code is in the APK.
 *
 * ```kotlin
 * dependencies {
 *     implementation("com.touchguard:touchguard:1.0.0")
 *     implementation("com.touchguard:touchguard-transport:1.0.0")
 * }
 * ```
 *
 * ## Wiring it, with a backend of your own
 *
 * ```kotlin
 * val keys = CachingIngestKeyProvider(this) { installationId ->
 *     // YOUR backend, over YOUR authenticated session. The one part nobody can write for you,
 *     // because only your backend knows who is logged in. Its side is one call, with a credential
 *     // that lives only on your server:
 *     //   POST {touchguard-backend}/v1/installations/{id}/key
 *     //   X-TG-Provisioning-Key: {TG_PROVISIONING_API_KEYS}
 *     //   → 201 {"secret": "…"}   # forward to the one install that asked; keep no copy
 *     myApi.touchGuardIngestKey(installationId)
 * }
 *
 * TouchGuard.initialize(this, TouchGuardConfig(enableRemoteReporting = true))
 * TouchGuard.setTransport(
 *     HttpTelemetryTransport(
 *         HttpTelemetryTransport.Configuration(baseUrl = "https://risk.example.com"),
 *         keyProvider = keys,
 *     ),
 * )
 * TouchGuard.start()
 * ```
 *
 * ## …or with nothing but the base URL
 *
 * If there is no backend to vouch for an install, [SelfEnrollment] lets the app claim its own key
 * directly from the collector — one URL, no credential anywhere in the APK. Read the trade-off on
 * that class before enabling it: an unauthenticated endpoint cannot tell your app from anyone who can
 * reach the address.
 *
 * ```kotlin
 * val baseUrl = "https://risk.example.com"
 * TouchGuard.setTransport(
 *     HttpTelemetryTransport(
 *         HttpTelemetryTransport.Configuration(baseUrl = baseUrl),
 *         keyProvider = CachingIngestKeyProvider(this, SelfEnrollment.fetch(baseUrl)),
 *     ),
 * )
 * ```
 *
 * See `docs/android.md` for the production checklist and `docs/backend.md` for the server half.
 */
public object TouchGuardTransport {
    /** Bumped when the wire behavior of this module changes in a way a server could notice. */
    public const val VERSION: String = "1.0.0"
}
