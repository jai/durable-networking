import DurableNetworking
import Foundation
import Synchronization
import Testing

struct RetryAfterTransportTests {
    private let url = URL(string: "https://example.test/items")!

    @Test func aReadRefusedFor30SecondsIsNotSentAgainFor30Seconds() async throws {
        let time = FakeTime()
        let server = Server([.init(429, retryAfter: "30", body: "slow down"), .init(200)])
        let transport = RetryAfterTransport(inner: server, pauses: time.pauses())

        #expect(try await transport.send(URLRequest(url: url)).1.statusCode == 429)
        for second in 1..<30 {
            time.advance(by: .seconds(1))
            let (data, response) = try await transport.send(URLRequest(url: url))
            #expect(response.statusCode == 429 && data == Data("slow down".utf8))
            #expect(response.value(forHTTPHeaderField: "Retry-After") == "\(30 - second)")
        }
        #expect(server.sent.count == 1)

        time.advance(by: .seconds(1))
        #expect(try await transport.send(URLRequest(url: url)).1.statusCode == 200)
        #expect(server.sent.count == 2)
    }

    @Test func theQueryDoesNotMakeAnotherRouteAndAnotherPathDoes() async throws {
        let server = Server([.init(503, retryAfter: "30"), .init(200)])
        let transport = RetryAfterTransport(inner: server, pauses: FakeTime().pauses())
        _ = try await transport.send(URLRequest(url: url.appending(queryItems: [.init(name: "after", value: "1")])))
        let next = URLRequest(url: url.appending(queryItems: [.init(name: "after", value: "2")]))
        #expect(try await transport.send(next).1.statusCode == 503 && server.sent.count == 1)

        let other = URLRequest(url: url.appending(path: "other"))
        #expect(try await transport.send(other).1.statusCode == 200 && server.sent.count == 2)
    }

    @Test func aWriteIsAlwaysSent() async throws {
        let server = Server([.init(429, retryAfter: "30"), .init(200)])
        let transport = RetryAfterTransport(inner: server, pauses: FakeTime().pauses())
        _ = try await transport.send(URLRequest(url: url))
        var write = URLRequest(url: url)
        write.httpMethod = "POST"
        #expect(try await transport.send(write).1.statusCode == 200 && server.sent.count == 2)
    }

    @Test(arguments: [
        (404, "30"), (200, "30"), (429, nil), (429, "0"), (429, "soon"), (503, "-5"),
        (503, "Thu, 01 Jan 1970 00:00:00 GMT"),
    ] as [(Int, String?)])
    func anAnswerThatAsksForNoPauseHoldsNothing(status: Int, retryAfter: String?) async throws {
        let server = Server([.init(status, retryAfter: retryAfter), .init(200)])
        let transport = RetryAfterTransport(inner: server, pauses: FakeTime().pauses())
        _ = try await transport.send(URLRequest(url: url))
        #expect(try await transport.send(URLRequest(url: url)).1.statusCode == 200)
    }

    @Test func aDateIsAPauseUntilThen() async throws {
        let time = FakeTime() // Starts at 2026-12-24 00:00:00 GMT.
        let server = Server([.init(503, retryAfter: "Thu, 24 Dec 2026 00:01:00 GMT"), .init(200)])
        let transport = RetryAfterTransport(inner: server, pauses: time.pauses())
        _ = try await transport.send(URLRequest(url: url))
        time.advance(by: .seconds(59))
        #expect(try await transport.send(URLRequest(url: url)).1.statusCode == 503)
        time.advance(by: .seconds(1))
        #expect(try await transport.send(URLRequest(url: url)).1.statusCode == 200)
    }

    @Test func aWaitTooLongToBelieveEndsAfterADay() async throws {
        let time = FakeTime()
        let server = Server([.init(429, retryAfter: "99999999999999999999999"), .init(200)])
        let transport = RetryAfterTransport(inner: server, pauses: time.pauses())
        _ = try await transport.send(URLRequest(url: url))
        time.advance(by: RetryAfterPauses.longest)
        #expect(try await transport.send(URLRequest(url: url)).1.statusCode == 200)
    }

    /// Reads on the wire together: neither an answer nor a shorter pause that comes later cuts the first pause short.
    @Test func ofReadsSentTogetherTheLongestPauseHolds() async throws {
        let time = FakeTime()
        let server = Server([.init(429, retryAfter: "30"), .init(429, retryAfter: "5"), .init(200)], together: 3)
        let transport = RetryAfterTransport(inner: server, pauses: time.pauses())
        await withTaskGroup(of: Void.self) { group in
            for _ in 0..<3 {
                group.addTask { _ = try? await transport.send(URLRequest(url: url)) }
            }
        }
        time.advance(by: .seconds(29))
        #expect(try await transport.send(URLRequest(url: url)).1.statusCode == 429)
        #expect(server.sent.count == 3)
    }

    @Test func transportsWithTheSamePausesHoldEachOthersReads() async throws {
        let pauses = FakeTime().pauses()
        let live = RetryAfterTransport(inner: Server([.init(429, retryAfter: "30")]), pauses: pauses)
        let kept = Server([.init(200)])
        _ = try await live.send(URLRequest(url: url))
        let answer = try await RetryAfterTransport(inner: kept, pauses: pauses).send(URLRequest(url: url))
        #expect(answer.1.statusCode == 429 && kept.sent.isEmpty)
    }

    /// The first read waits to repeat by itself; another of the same route must not go out meanwhile.
    @Test func aReadWaitingToRepeatHoldsTheOthersOfItsRoute() async throws {
        let time = FakeTime()
        let pauses = time.pauses()
        let server = Server([.init(503, retryAfter: "5"), .init(200)])
        let held = RetryAfterTransport(inner: server, pauses: pauses)
        let meanwhile = Mutex<Int?>(nil)
        let transport = RetryAfterTransport(
            inner: RetryingTransport(inner: held, isInForeground: { true }, sleep: { wait in
                let other = try await RetryAfterTransport(inner: held, pauses: pauses).send(URLRequest(url: url))
                meanwhile.withLock { $0 = other.1.statusCode }
                #expect(server.sent.count == 1)
                time.advance(by: wait)
            }),
            pauses: pauses
        )
        #expect(try await transport.send(URLRequest(url: url)).1.statusCode == 200)
        #expect(meanwhile.withLock { $0 } == 503 && server.sent.count == 2)
    }

    /// Any run of answers, asked for at any moments: no read reaches the server inside a pause it asked for.
    @Test(arguments: 0..<100 as Range<UInt64>)
    func noReadIsEverSentBeforeRetryAfter(seed: UInt64) async throws {
        var random = Seeded(state: seed)
        let time = FakeTime()
        let answers = (0..<60).map { _ in
            Server.Answer(
                [200, 429, 500, 502, 503, 504].randomElement(using: &random)!,
                retryAfter: Bool.random(using: &random) ? "\(Int.random(in: 0...90, using: &random))" : nil
            )
        }
        let server = Server(answers)
        let transport = RetryAfterTransport(inner: server, pauses: time.pauses())
        var pausedUntil = time.elapsed
        for _ in 0..<200 where server.sent.count < answers.count {
            let before = server.sent.count
            _ = try await transport.send(URLRequest(url: url))
            if server.sent.count > before {
                #expect(time.elapsed >= pausedUntil)
                let answer = answers[before]
                if answer.status != 200, let wait = answer.retryAfter.flatMap(Int.init) {
                    pausedUntil = time.elapsed + .seconds(wait)
                }
            } else {
                #expect(time.elapsed < pausedUntil)
            }
            time.advance(by: .milliseconds(Int.random(in: 0...20_000, using: &random)))
        }
    }
}

/// A clock the test moves.
private final class FakeTime: Sendable {
    private let moved = Mutex<Duration>(.zero)

    var elapsed: Duration { moved.withLock { $0 } }

    func advance(by step: Duration) {
        moved.withLock { $0 += step }
    }

    func pauses() -> RetryAfterPauses {
        RetryAfterPauses(
            elapsed: { self.elapsed },
            date: { Date(timeIntervalSince1970: 1_798_070_400 + self.elapsed / .seconds(1)) }
        )
    }
}

/// Answers in order; the first `together` reads are answered once all of them have arrived.
private final class Server: HTTPTransport, Sendable {
    struct Answer: Sendable {
        let status: Int
        let retryAfter: String?
        let body: String

        init(_ status: Int, retryAfter: String? = nil, body: String = "{}") {
            self.status = status
            self.retryAfter = retryAfter
            self.body = body
        }
    }

    private struct State {
        var answers: [Answer]
        var sent: [URLRequest] = []
        var waiting: [CheckedContinuation<Void, Never>] = []
    }

    private let state: Mutex<State>
    private let together: Int

    init(_ answers: [Answer], together: Int = 1) {
        state = Mutex(State(answers: answers))
        self.together = together
    }

    var sent: [URLRequest] { state.withLock { $0.sent } }

    func send(_ request: URLRequest) async throws -> (Data, HTTPURLResponse) {
        let answer = try state.withLock { state in
            state.sent.append(request)
            guard !state.answers.isEmpty else { throw URLError(.notConnectedToInternet) }
            return state.answers.removeFirst()
        }
        await withCheckedContinuation { continuation in
            let ready = state.withLock { state in
                state.waiting.append(continuation)
                guard state.sent.count >= together else { return [CheckedContinuation<Void, Never>]() }
                defer { state.waiting = [] }
                return state.waiting
            }
            ready.forEach { $0.resume() }
        }
        let headers = answer.retryAfter.map { ["Retry-After": $0] }
        return (
            Data(answer.body.utf8),
            HTTPURLResponse(url: request.url!, statusCode: answer.status, httpVersion: nil, headerFields: headers)!
        )
    }
}
