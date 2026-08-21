/// # TouchGuardTransport
///
/// A ready-made ``TelemetryTransport`` that signs reports and POSTs them to
/// `POST /v1/results`, plus the key handling that has to go with it.
///
/// ## Why this is a separate product
///
/// `TouchGuard` itself still ships no HTTP client, no endpoint and no credential, and that is not an
/// omission — it is the reason the SDK can be dropped into an app without asking anyone to trust it
/// with a secret. The objection has always been to a transport that *carries* a credential, not to
/// the boilerplate of signing a request. Everything an integrator would otherwise hand-copy — the
/// envelope, the HMAC signing string, the 401-and-refresh dance, the rate gate — is here, while both
/// values that must not be compiled into an app remain arguments the host supplies:
///
/// * the **base URL** comes from ``HTTPTelemetryTransport/Configuration``, so this module names no
///   server;
/// * the **ingest key** comes from an ``IngestKeyProvider``, which fetches it from the host's own
///   authenticated backend at runtime and never from a literal in the binary (§95).
///
/// Linking is opt-in: an app that wants to stay fully offline depends on `TouchGuard` alone and this
/// code is not in the binary at all.
///
/// ## Wiring it
///
/// ```swift
/// // 1. Where the key comes from — YOUR backend, over YOUR authenticated session. This is the one
/// //    part nobody can write for you, because only your backend knows who is logged in.
/// let keys = KeychainIngestKeyProvider { installationId in
///     try await MyAPI.shared.touchGuardIngestKey(installationId: installationId)
/// }
///
/// // 2. Where reports go.
/// var configuration = HTTPTelemetryTransport.Configuration(
///     baseURL: URL(string: "https://risk.example.com")!
/// )
/// configuration.debugLogging = true
///
/// // 3. Hand it to the SDK.
/// TouchGuard.shared.initialize(config)
/// TouchGuard.shared.setTransport(HTTPTelemetryTransport(configuration, keyProvider: keys))
/// TouchGuard.shared.start()
/// ```
///
/// Your backend's side of step 1 is one call, with a credential that lives only on your server:
///
/// ```
/// POST {touchguard-backend}/v1/installations/{installationId}/key
/// X-TG-Provisioning-Key: {TG_PROVISIONING_API_KEYS}
/// → 201 {"secret": "…"}      # forward this to the one install that asked; keep no copy
/// ```
///
/// See `docs/ios.md` for the full production checklist and `docs/backend.md` for the server half.
enum TouchGuardTransportModule {
    /// Bumped when the wire behavior of this module changes in a way a server could notice.
    static let version = "1.0.0"
}
