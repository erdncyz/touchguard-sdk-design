import Foundation
import os

/// One HTTP round trip. The seam that lets the transport be tested without a server.
///
/// Deliberately narrower than `URLSession`: a request in, a status and body out. The transport needs
/// nothing else, and a narrow seam is a fake a test can write in ten lines.
public protocol HTTPSender: Sendable {
    /// - Returns: the response status and body.
    /// - Throws: on a transport failure — offline, DNS, TLS, timeout. Never for an HTTP status.
    func send(_ request: HTTPRequest) async throws -> HTTPResponse
}

/// A request, as a value type. Not `URLRequest`, so this module's contract does not vary with
/// Foundation's `Sendable` annotations across platforms and toolchains.
public struct HTTPRequest: Sendable {
    public let url: URL
    public let method: String
    public let headers: [String: String]
    public let body: Data

    public init(url: URL, method: String = "POST", headers: [String: String], body: Data) {
        self.url = url
        self.method = method
        self.headers = headers
        self.body = body
    }
}

public struct HTTPResponse: Sendable {
    public let status: Int
    public let body: Data
    public let headers: [String: String]

    public init(status: Int, body: Data = Data(), headers: [String: String] = [:]) {
        self.status = status
        self.body = body
        self.headers = headers
    }

    /// `Retry-After`, in seconds, when the server sent one. Only the delta-seconds form is parsed;
    /// the HTTP-date form is legal but the backend never sends it.
    public var retryAfterSeconds: TimeInterval? {
        for (name, value) in headers where name.lowercased() == "retry-after" {
            if let seconds = TimeInterval(value.trimmingCharacters(in: .whitespaces)) {
                return seconds
            }
        }
        return nil
    }
}

/// The default sender.
///
/// `URLSessionConfiguration.ephemeral`: no cookie store, no credential store and no disk cache, so a
/// report cannot leave a copy of itself on disk and no cookie can attach the host app's session to a
/// telemetry request by accident.
public struct URLSessionHTTPSender: HTTPSender {

    private let session: URLSession

    public init(timeout: TimeInterval = 10) {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.timeoutIntervalForRequest = timeout
        configuration.httpCookieStorage = nil
        configuration.httpShouldSetCookies = false
        // Telemetry is not worth waking the radio for on its own; if the network is unavailable the
        // report is dropped and the next analysis produces another one.
        configuration.waitsForConnectivity = false
        self.session = URLSession(configuration: configuration)
    }

    public func send(_ request: HTTPRequest) async throws -> HTTPResponse {
        var urlRequest = URLRequest(url: request.url)
        urlRequest.httpMethod = request.method
        urlRequest.httpBody = request.body
        for (name, value) in request.headers {
            urlRequest.setValue(value, forHTTPHeaderField: name)
        }

        let (data, response) = try await session.data(for: urlRequest)
        let http = response as? HTTPURLResponse
        var headers: [String: String] = [:]
        for (name, value) in http?.allHeaderFields ?? [:] {
            if let name = name as? String, let value = value as? String { headers[name] = value }
        }
        return HTTPResponse(status: http?.statusCode ?? -1, body: data, headers: headers)
    }
}

// ------------------------------------------------------------------------------------------------
// Logging
// ------------------------------------------------------------------------------------------------

/// The same two rules as the SDK's own `Log`: nothing at all unless the integrator asked for it, and
/// no behavioral data in any line. Warnings are always emitted — a silent reporting failure is
/// indistinguishable from "the SDK is not working", which is precisely the confusion this module
/// exists to remove.
struct TransportLog: Sendable {

    private static let logger = Logger(subsystem: "com.touchguard", category: "transport")

    let enabled: Bool

    func debug(_ message: String) {
        guard enabled else { return }
        Self.logger.debug("\(message, privacy: .public)")
    }

    func warn(_ message: String) {
        Self.logger.warning("\(message, privacy: .public)")
    }
}
