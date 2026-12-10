# CI workflow

DurableNetworking follows Jai's personal CI standard ([personal-ci-standard.md](https://github.com/jai/skills/blob/main/jstack/skills/personal-projects/references/personal-ci-standard.md), Part 1). This file is Part 2 for this repo: what DurableNetworking runs, where, and each deviation from Part 1.

## Component and triggers

`sdk` is this repository's package, versioned by `vX.Y.Z` for SwiftPM. The Swift libraries and relay support form the SDK. The demo apps exercise the SDK and are test consumers, not separately shipped products.

`lint-sdk`, `test-unit-sdk` and `test-integration-sdk` run on changed `main` commits, through `workflow_call` on each SDK RC, and by manual dispatch. `lint-workflows` checks workflow changes. `test-ui-sdk` runs from `release` (and manual dispatch), on iPhone and native macOS.

`generate-release-candidate` is started by the external release clock every three hours. It reads conventional commits with git-cliff and tags `main` as `rc-sdk-v<version>-<commit>`. A queued/running SDK release prevents another candidate. A failed candidate stays recorded; a later fix makes the next candidate. `release` owns its concurrency group until all gates finish. Lint and unit checks start first; integration follows unit success, then full UI follows all cheaper gates. Only then does it obtain publishing credentials and tag the tested commit `vX.Y.Z`.

## Test boundaries

- `DurableNetworkingTests` and `DurableNetworkingTestingTests` contain wire, state, retry, deadline and policy logic with scripted dependencies. Deadline and retry waits use an injected clock.
- `DurableNetworkingIntegrationTests` owns the real queue/read-store files and local relay processes. Python deployment-template files and generated-vector comparisons run here too. The pure Python VPC resolver cases run as socket-blocked units. Network, filesystem, processes and real elapsed-time APIs are banned from the Swift unit folders by SwiftLint.

Native UI plans include complete XCTest targets, with Xcode's standard `-retry-tests-on-failure -test-iterations 2`.

## Setup, checks and cleanup

Each job checks out sources, prepares its pinned tools/dependencies and destination or local services, then runs its named checks. Lint includes typechecking/building shipped Swift products, demo consumers, and API compatibility comparison.

The pre-commit hook runs `make fix FILES=<staged files>`, stages those fixes and runs the affected SDK/workflow lint targets. The pre-push hook runs `make test-unit-sdk`.

Native checks and both UI platforms use GitHub-hosted `xcode-27` runners. Release metadata and workflow lint use hosted Ubuntu. UI jobs create and delete their own simulator, and upload original result bundles/screenshots only on failure, retained for three days. GitHub discards each job's VM afterward.

## Commands

- `make lint-sdk`: formatting, static analysis ([apple-lint](https://github.com/jai/apple-lint) included), package build and API compatibility.
- `make lint-workflows`: actionlint.
- `make fix FILES=<files>`: pinned formatter and lint auto-fixes.
- `make test-unit-sdk`: isolated Swift and Python tests (Python sockets blocked, order randomized).
- `make test-integration-sdk`: local storage/service and fixture tests, plus generated wire-vector comparison.
- `make test-ui-sdk PLATFORM=ios SIMULATOR=<owned-id>` or `PLATFORM=mac`: native UI plan against prepared local services.
- `make lint` and `make all-tests`: all corresponding named targets.

## Deviations from Part 1

Each names what it changes in `personal-ci-standard.md`, why, and Jai's approval.

- **`sdk` releases as `v<version>`** (not `sdk-v<version>`) for Swift Package Manager compatibility. Approved by Jai, 2026-11-29.
- **`test-ui-sdk.yml` runs on RCs and manual dispatch only**, not on `main` pushes, to keep hosted Mac usage bounded. Approved by Jai, 2026-11-29.
