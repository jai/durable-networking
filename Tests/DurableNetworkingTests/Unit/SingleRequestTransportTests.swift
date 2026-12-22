@testable import DurableNetworking
import Foundation
import Testing

struct SingleRequestTransportTests {
    @Test func ephemeralSessionRefusesBodyPreservingRedirects() async throws {
        let session = SingleRequestTransport(timeout: 3).makeSession()
        defer { session.invalidateAndCancel() }
        #expect(session.configuration.timeoutIntervalForRequest == 3)
        #expect(session.configuration.timeoutIntervalForResource == 3)
        #expect(session.configuration.urlCache == nil)
        #expect(session.configuration.httpCookieStorage == nil)
        #expect(session.configuration.urlCredentialStorage == nil)
        let delegate = try #require(session.delegate as? RedirectRefusal)
        let origin = try #require(URL(string: "https://synthetic.invalid/capture"))
        let other = try #require(URL(string: "https://other.invalid/"))
        let task = session.dataTask(with: origin)
        defer { task.cancel() }
        for target in [origin, other] {
            let redirect = try #require(HTTPURLResponse(
                url: origin, statusCode: 307, httpVersion: nil, headerFields: ["Location": target.absoluteString]
            ))
            let next: URLRequest? = await withCheckedContinuation { continuation in
                delegate.urlSession(
                    session, task: task, willPerformHTTPRedirection: redirect, newRequest: URLRequest(url: target)
                ) { continuation.resume(returning: $0) }
            }
            #expect(next == nil)
        }
    }
}
