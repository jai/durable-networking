import DurableNetworking
import Foundation
import Testing

/// A file the app already has goes to the background session as it is, once per id.
struct BackgroundUploadsTests {
    @Test func aFileIsHandedOverOncePerIdAndAMissingFileIsNot() async throws {
        let folder = FileManager.default.temporaryDirectory.appending(path: "uploads-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: folder) }
        let file = folder.appending(path: "clip.mp4")
        try Data(repeating: 7, count: 1024).write(to: file)
        let uploads = BackgroundUploads(
            identifier: "durable-networking.tests.\(UUID().uuidString)", logSubsystem: "durable-networking.tests",
            directory: folder, request: { _ in nil }, answered: { _, _, _ in }
        )
        // Nothing listens here, so the system holds the upload while the test looks.
        var request = URLRequest(url: try #require(URL(string: "http://127.0.0.1:9/upload")))
        request.httpMethod = "PUT"

        #expect(await uploads.handOff(id: "clip-1", request: request, fromFile: file))
        #expect(await uploads.ids().contains("clip-1"))
        #expect(await !uploads.handOff(id: "clip-1", request: request, fromFile: file), "the system has it already")
        #expect(await !uploads.handOff(id: "clip-2", request: request, fromFile: folder.appending(path: "gone.mp4")))
        #expect(FileManager.default.fileExists(atPath: file.path), "the app's file stays where it was")

        await uploads.cancel(id: "clip-1")
    }
}
