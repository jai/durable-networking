import Foundation
import Synchronization

/// Keeps reads away from a route whose server asked for a pause. After a `429` or a `5xx` with `Retry-After`, a `GET`
/// of the same URL, whatever its query, is not sent until that time is over: the caller gets the server's refusal
/// again, at once, with the seconds left as its `Retry-After`. So no loop, screen or pull can ask too soon, and none
/// waits on a request that was never sent. Writes pass through: the `Outbox` does their waiting.
///
/// With a `RetryingTransport`, put one on each side of it, with the same `pauses`: the inner one holds a pause from the
/// moment the server asks, repeats included, and the outer one keeps held-back reads from whatever counts requests.
public struct RetryAfterTransport: HTTPTransport {
    private let inner: any HTTPTransport
    private let pauses: RetryAfterPauses

    /// Transports that reach the same server share `pauses`.
    public init(inner: any HTTPTransport, pauses: RetryAfterPauses = RetryAfterPauses()) {
        self.inner = inner
        self.pauses = pauses
    }

    public func send(_ request: URLRequest) async throws -> (Data, HTTPURLResponse) {
        guard (request.httpMethod ?? "GET") == "GET", let url = request.url else {
            return try await inner.send(request)
        }
        if let refusal = pauses.refusal(of: url) {
            return refusal
        }
        let answer = try await inner.send(request)
        pauses.take(answer, from: url)
        return answer
    }
}

/// The pauses servers have asked for, by route.
public final class RetryAfterPauses: Sendable {
    /// The longest pause kept: a wrong header must not silence a route until the next launch.
    public static let longest: Duration = .seconds(24 * 3_600)

    private struct Pause: Sendable {
        let until: Duration
        let data: Data
        let status: Int
        let headers: [String: String]
    }

    private let held = Mutex<[URL: Pause]>([:])
    private let elapsed: @Sendable () -> Duration
    private let date: @Sendable () -> Date

    /// `elapsed` is the time passed since any fixed moment, and times the pauses; `date` reads a `Retry-After` given as
    /// a date.
    public init(
        elapsed: @escaping @Sendable () -> Duration = { [start = ContinuousClock.now] in ContinuousClock.now - start },
        date: @escaping @Sendable () -> Date = { .now }
    ) {
        self.elapsed = elapsed
        self.date = date
    }

    /// The refusal a read of `url` gets without being sent, while its route's pause lasts.
    func refusal(of url: URL) -> (Data, HTTPURLResponse)? {
        let now = elapsed()
        let route = Self.route(of: url)
        let pause = held.withLock { held -> Pause? in
            if let pause = held[route], pause.until > now {
                return pause
            }
            held[route] = nil
            return nil
        }
        guard let pause else {
            return nil
        }
        var headers = pause.headers.filter { $0.key.caseInsensitiveCompare("Retry-After") != .orderedSame }
        headers["Retry-After"] = String(Int((pause.until - now).seconds.rounded(.up)))
        return HTTPURLResponse(url: url, statusCode: pause.status, httpVersion: "HTTP/1.1", headerFields: headers)
            .map { (pause.data, $0) }
    }

    /// Holds the pause an answer asks for. One already held for longer stays: of two reads sent together, the later
    /// answer must not cut the other's pause short.
    func take(_ answer: (Data, HTTPURLResponse), from url: URL) {
        let (data, response) = answer
        guard response.statusCode == 429 || (500..<600).contains(response.statusCode),
              let wait = Self.wait(response.value(forHTTPHeaderField: "Retry-After"), at: date()), wait > .zero
        else {
            return
        }
        let headers = response.allHeaderFields.reduce(into: [String: String]()) { kept, field in
            if let name = field.key as? String, let value = field.value as? String {
                kept[name] = value
            }
        }
        let until = elapsed() + min(wait, Self.longest)
        let pause = Pause(until: until, data: data, status: response.statusCode, headers: headers)
        held.withLock { held in
            let route = Self.route(of: url)
            if held[route].map({ $0.until < until }) ?? true {
                held[route] = pause
            }
        }
    }

    /// The URL without its query: a cursor or a page changes with every read of one route.
    private static func route(of url: URL) -> URL {
        var parts = URLComponents(url: url, resolvingAgainstBaseURL: true)
        parts?.query = nil
        parts?.fragment = nil
        return parts?.url ?? url
    }

    /// `Retry-After` in seconds, or as the date form servers send today (RFC 9110's IMF-fixdate), by this device's clock.
    static func wait(_ header: String?, at date: Date) -> Duration? {
        guard let header = header?.trimmingCharacters(in: .whitespaces), !header.isEmpty else {
            return nil
        }
        if header.allSatisfy(\.isASCII), header.allSatisfy(\.isNumber) {
            // Too many digits for an `Int` is still a very long wait.
            return Int(header).map { min(.seconds($0), longest) } ?? longest
        }
        let format = DateFormatter()
        format.locale = Locale(identifier: "en_US_POSIX")
        format.timeZone = TimeZone(identifier: "GMT")
        format.dateFormat = "EEE, dd MMM yyyy HH:mm:ss 'GMT'"
        return format.date(from: header).map {
            .seconds(min(max(0, $0.timeIntervalSince(date)), longest.seconds))
        }
    }
}
