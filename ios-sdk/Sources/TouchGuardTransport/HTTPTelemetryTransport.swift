import CryptoKit
import Foundation
import TouchGuard

/// Signs one report and POSTs it to `POST /v1/results`.
///
/// The signature is `HMAC-SHA256(key, "\(timestamp).\(nonce).\(sha256(body))")` in lowercase hex,
/// matching `backend/app/security.py`. The body is bound in by hash rather than by re-serialization,
/// so the bytes that are signed are exactly the bytes that are sent — key order and whitespace cannot
/// drift between signer and verifier.
///
/// An actor, so the rate gate and the retry bookkeeping are coherent without a lock: the SDK reports
/// from a detached task after every analysis, which is several times a second while a person is
/// touching the screen.
///
/// ## What it does about each answer
///
/// | Status | Meaning | This transport |
/// |---|---|---|
/// | 202 | accepted | done |
/// | 401 | the key is not accepted | discard it, re-fetch, retry **once** |
/// | 429 | rate limited | honour `Retry-After` before the next attempt |
/// | 400 | schema violation | give up; a retry sends the same bytes and fails the same way |
/// | 409 | replayed nonce | give up; the next report gets a fresh nonce anyway |
/// | 413/503/5xx | server-side | give up; the next analysis produces a newer report |
///
/// Nothing is queued and nothing is persisted for retry. That is a deliberate product decision, not
/// an unfinished one: a report describes *now*, a queue of stale verdicts is worth less than the
/// freshest one, and a disk-backed outbox of behavioral aggregates is a privacy liability the local
/// analysis does not need. A reporting failure is not a detection failure — ``TouchGuard`` keeps
/// classifying locally either way (§53).
public actor HTTPTelemetryTransport: TelemetryTransport {

    // --------------------------------------------------------------------------------------------
    // Configuration
    // --------------------------------------------------------------------------------------------

    public struct Configuration: Sendable {

        /// The integrator's own server. This module names no default: an SDK with a default endpoint
        /// is an SDK that reports somewhere its integrator did not choose.
        public var baseURL: URL

        /// No report is sent more often than this, however often the SDK analyses.
        ///
        /// Five seconds against the SDK's 250 ms default analysis interval is a 20:1 reduction, and
        /// the reason is not bandwidth: the backend rate-limits to 60 requests per minute per
        /// installation, and a console row every 250 ms is unreadable. Set it lower only if a server
        /// actually consumes the extra resolution.
        public var minimumReportInterval: TimeInterval = 5

        public var requestTimeout: TimeInterval = 10

        /// Allow a plaintext `http://` base URL.
        ///
        /// Off by default, and the transport refuses to send rather than downgrading silently.
        /// Plaintext telemetry is readable *and rewritable* in flight — an attacker on the path can
        /// turn every `AUTOMATION` into `HUMAN`, which defeats the entire feature. Turn this on only
        /// for a LAN test rig against a backend started with `TG_REQUIRE_HTTPS=false`.
        public var allowsInsecureHTTP = false

        public var debugLogging = false

        public init(baseURL: URL) {
            self.baseURL = baseURL
        }

        var resultsURL: URL {
            baseURL.appendingPathComponent("v1/results")
        }

        /// Nil when the configuration is usable, otherwise why it is not.
        var rejection: String? {
            let scheme = baseURL.scheme?.lowercased()
            if scheme == "https" { return nil }
            if scheme == "http" && allowsInsecureHTTP { return nil }
            if scheme == "http" {
                return "baseURL is plaintext http. Telemetry over http can be rewritten in flight; "
                    + "set allowsInsecureHTTP = true only for a local test rig."
            }
            return "baseURL must be http or https, not \(scheme ?? "nothing")."
        }
    }

    // --------------------------------------------------------------------------------------------
    // State
    // --------------------------------------------------------------------------------------------

    private let configuration: Configuration
    private let keyProvider: IngestKeyProvider
    private let sender: HTTPSender
    private let now: @Sendable () -> Date
    private let nonce: @Sendable () -> String
    private let logger: TransportLog

    /// When the next report may be attempted. Moved forward on every attempt by
    /// ``Configuration/minimumReportInterval``, and further by a `Retry-After`.
    private var nextAttemptAt: Date?

    /// Emitted once rather than per report: a misconfigured base URL would otherwise produce a log
    /// line several times a second for the life of the process.
    private var loggedRejection = false

    public init(
        _ configuration: Configuration,
        keyProvider: IngestKeyProvider,
        sender: HTTPSender? = nil,
        now: @escaping @Sendable () -> Date = Date.init,
        nonce: @escaping @Sendable () -> String = { UUID().uuidString }
    ) {
        self.configuration = configuration
        self.keyProvider = keyProvider
        self.sender = sender ?? URLSessionHTTPSender(timeout: configuration.requestTimeout)
        self.now = now
        self.nonce = nonce
        self.logger = TransportLog(enabled: configuration.debugLogging)
    }

    // --------------------------------------------------------------------------------------------
    // TelemetryTransport
    // --------------------------------------------------------------------------------------------

    public func send(_ payload: TelemetryPayload) async -> Bool {
        if let rejection = configuration.rejection {
            if !loggedRejection {
                loggedRejection = true
                logger.warn("refusing to report: \(rejection)")
            }
            return false
        }

        let attemptedAt = now()
        guard reserveSlot(at: attemptedAt) else { return false }

        let body: Data
        do {
            body = try TelemetryEnvelope.encode(payload)
        } catch {
            // Not retryable and not the server's fault: the same payload shape will fail again.
            logger.warn("could not serialize the telemetry envelope: \(error)")
            return false
        }

        // One retry, and only for 401. Any more would mean a device with a genuinely revoked key
        // hammering the provisioning path on every analysis.
        for attempt in 0...1 {
            let key: String
            do {
                key = try await keyProvider.ingestKey(forInstallation: payload.installationId)
            } catch {
                logger.warn("no ingest key available, so nothing was reported: \(error)")
                return false
            }

            let response: HTTPResponse
            do {
                response = try await sender.send(request(body: body, payload: payload, key: key))
            } catch {
                // Offline, DNS, TLS, timeout. Expected on a phone and not worth a warning beyond
                // debug: the next analysis produces a fresher report to try with.
                logger.debug("report not delivered: \(error.localizedDescription)")
                return false
            }

            switch response.status {
            case 202:
                logger.debug("reported \(payload.classification.rawValue)")
                return true

            case 401 where attempt == 0:
                // Either the key was rotated on the server or this install's key was revoked. Both
                // are answered the same way: forget it and ask the host's backend for the current
                // one. If that fails too, the second 401 falls through to the case below.
                logger.debug("ingest rejected the key; re-fetching and retrying once")
                await keyProvider.discardIngestKey(forInstallation: payload.installationId)
                continue

            case 429:
                // The server told us how long to wait; a client that ignores that is the reason the
                // limit exists. Applied on top of the interval already reserved.
                let retryAfter = response.retryAfterSeconds ?? configuration.minimumReportInterval
                nextAttemptAt = attemptedAt.addingTimeInterval(retryAfter)
                logger.debug("rate limited; not reporting again for \(Int(retryAfter))s")
                return false

            default:
                // Logged loudly, and this is the reason: a silent 401 or 400 here looks exactly like
                // "the SDK isn't working", which sends an integrator hunting through detection code
                // for a problem that is one header or one field name.
                logger.warn(
                    "ingest refused \(response.status): "
                        + (String(data: response.body, encoding: .utf8) ?? "<no body>")
                )
                return false
            }
        }
        return false
    }

    // --------------------------------------------------------------------------------------------
    // Internals
    // --------------------------------------------------------------------------------------------

    /// Reserves this instant's send slot.
    ///
    /// The slot is spent on the *attempt*, not on success: gating only successes would let a server
    /// that is down be retried on every analysis, several times a second, for as long as it is down.
    private func reserveSlot(at instant: Date) -> Bool {
        if let nextAttemptAt, instant < nextAttemptAt { return false }
        nextAttemptAt = instant.addingTimeInterval(configuration.minimumReportInterval)
        return true
    }

    private func request(body: Data, payload: TelemetryPayload, key: String) -> HTTPRequest {
        // Fresh per attempt: reusing the nonce of a rejected attempt would earn a 409 for a replay
        // that never happened.
        let timestamp = Int64(now().timeIntervalSince1970 * 1000)
        let nonce = self.nonce()
        let signature = Self.sign(body: body, timestamp: timestamp, nonce: nonce, key: key)

        return HTTPRequest(
            url: configuration.resultsURL,
            headers: [
                "Content-Type": "application/json",
                "X-TG-Installation": payload.installationId,
                "X-TG-Timestamp": String(timestamp),
                "X-TG-Nonce": nonce,
                "X-TG-Signature": signature,
            ],
            body: body
        )
    }

    /// `HMAC-SHA256(key, "timestamp.nonce.sha256(body)")`, lowercase hex.
    ///
    /// Internal rather than private so the test suite can assert the signing string against the same
    /// vector the backend's `test_auth_replay.py` uses. Two implementations of one format is exactly
    /// the kind of agreement that has to be tested rather than assumed.
    static func sign(body: Data, timestamp: Int64, nonce: String, key: String) -> String {
        let signingString = "\(timestamp).\(nonce).\(hex(SHA256.hash(data: body)))"
        return hex(
            HMAC<SHA256>.authenticationCode(
                for: Data(signingString.utf8),
                using: SymmetricKey(data: Data(key.utf8))
            )
        )
    }

    static func hex<D: Sequence>(_ digest: D) -> String where D.Element == UInt8 {
        digest.map { String(format: "%02x", $0) }.joined()
    }
}
