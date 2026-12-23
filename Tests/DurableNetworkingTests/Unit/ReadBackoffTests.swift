import DurableNetworking
import Testing

struct ReadBackoffTests {
    @Test func eachFailureInARowDoublesTheWaitUpToTheCapAndAnAnswerStartsOver() {
        var backoff = ReadBackoff(first: .seconds(4), cap: .seconds(60), random: { 0 })
        let waits = (0..<6).map { _ in backoff.failed() }
        #expect(waits == [4, 8, 16, 32, 60, 60].map { .seconds($0) })
        backoff.succeeded()
        #expect(backoff.failed() == .seconds(4))
    }

    /// Whatever the jitter, waits lie in `first...cap` and never shrink until a read answers.
    @Test(arguments: 0..<50 as Range<UInt64>)
    func waitsAreBoundedAndNeverShrinkUntilAnAnswer(seed: UInt64) {
        var random = Seeded(state: seed)
        let first = Duration.milliseconds(Int.random(in: 1...20_000, using: &random))
        let cap = first * Int.random(in: 1...40, using: &random)
        for _ in 0..<20 {
            var last = first
            // A new jitter for each run of failures, extremes included.
            let jitters = [0, 1, Double.random(in: 0...1, using: &random)]
            for jitter in jitters {
                var backoff = ReadBackoff(first: first, cap: cap, random: { jitter })
                last = first
                for _ in 0..<40 {
                    let wait = backoff.failed()
                    #expect(wait >= last && wait <= cap)
                    last = wait
                }
                #expect(last == cap)
                backoff.succeeded()
                #expect(backoff.failed() <= min(cap, first * 1.5))
            }
        }
    }
}

/// SplitMix64: a failing seed fails again.
struct Seeded: RandomNumberGenerator {
    var state: UInt64

    mutating func next() -> UInt64 {
        state &+= 0x9E37_79B9_7F4A_7C15
        var mixed = state
        mixed = (mixed ^ (mixed >> 30)) &* 0xBF58_476D_1CE4_E5B9
        mixed = (mixed ^ (mixed >> 27)) &* 0x94D0_49BB_1331_11EB
        return mixed ^ (mixed >> 31)
    }
}
