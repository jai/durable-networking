import Foundation

/// How long a loop that reads again and again waits after a read that failed: `first`, then twice as long after each
/// failure in a row, up to `cap`. With a little jitter, and never shorter than the wait before it. A read that
/// answers starts it over.
public struct ReadBackoff: Sendable {
    private let first: Duration
    private let cap: Duration
    private let random: @Sendable () -> Double
    private var failures = 0
    private var last: Duration = .zero

    /// `random` gives `0...1`; a test passes a constant.
    public init(
        first: Duration, cap: Duration, random: @escaping @Sendable () -> Double = { Double.random(in: 0...1) }
    ) {
        self.first = first
        self.cap = cap
        self.random = random
    }

    /// A read failed: the wait before the next one.
    public mutating func failed() -> Duration {
        let doubled = first * pow(2, Double(min(failures, 16)))
        failures += 1
        last = max(last, min(cap, doubled * (1 + random() / 2)))
        return last
    }

    /// A read answered: the next failure waits `first` again.
    public mutating func succeeded() {
        failures = 0
        last = .zero
    }
}
