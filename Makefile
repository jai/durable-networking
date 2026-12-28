SHELL := /bin/bash
.DEFAULT_GOAL := test-unit-sdk
JOBS ?= 4
X := mise exec
SWIFTFORMAT := $(X) swiftformat@0.64.7 -- swiftformat
APPLE_LINT := $(X) node@24 -- node scripts/apple-lint.mjs
SWIFTLINT := $(X) swiftlint@0.65.1 -- swiftlint lint --strict --quiet
SWIFTLINT_FIX := $(X) swiftlint@0.65.1 -- swiftlint lint --fix --quiet
RUFF := $(X) ruff@0.17.5 -- ruff
OXFMT := npx --yes oxfmt@0.78.0
PYTHON := .venv/bin/python -I
PYTEST := $(PYTHON) -m pytest -q -p no:cacheprovider
export FILES
.PHONY: fix lint-sdk lint-workflows test-unit-sdk test-integration-sdk test-ui-sdk lint all-tests

fix:
	@set -e; for file in $$FILES; do \
		case "$$file" in \
			*.swift) $(SWIFTFORMAT) "$$file"; $(APPLE_LINT) --check-swiftlint; $(SWIFTLINT_FIX) "$$file" ;; \
			*.py) $(RUFF) format "$$file"; $(RUFF) check --fix "$$file" ;; \
			*.js|*.mjs|*.ts) $(OXFMT) "$$file" ;; \
		esac; \
	done

lint-workflows:
	$(X) actionlint@1.7.12 -- actionlint

# Each component's test pyramid (scripts/test_pyramid.py, test-layers.json): fails when a layer gets more tests than a
# lower one beyond the recorded baseline, and when an `RC-Escape:` fix commit lacks a lower-layer test (or, where the
# repo has a push selection, a change to it). $(1) is the component.
test-pyramid = python3 -I scripts/test_pyramid.py check --component $(1) && \
	python3 -I scripts/test_pyramid.py escapes --component $(1)
SCRIPT_TESTS = python3 -I -m unittest discover -s scripts -p 'test_test_pyramid.py'

lint-sdk:
	$(SWIFTFORMAT) Sources Tests Demo Package.swift --lint
	$(APPLE_LINT) --check-swiftlint && $(SWIFTLINT)
	$(X) node@24 swiftlint@0.65.1 -- node --test scripts/swiftlint.test.mjs
	$(APPLE_LINT)
	report=$$(mktemp); trap 'rm -f "$$report"' EXIT; \
		$(APPLE_LINT) --check-swiftlint && \
		{ $(SWIFTLINT) --config swiftlint/hosts.yml swiftlint/probe/Probe.swift > "$$report" 2>&1 || true; } && \
		cat "$$report"; test "$$(grep -cE '\((no_direct_networking|no_network_framework_import)\)' "$$report")" = 4
	$(RUFF) format --check Demo/server Tools/satmux/vectors.py Tools/satmux/relay .claude/hooks
	$(RUFF) check Demo/server Tools/satmux/vectors.py Tools/satmux/relay .claude/hooks
	swift build -j $(JOBS)
	base=$$(git tag -l 'v[0-9]*' --sort=-v:refname | head -1); test -n "$$base"; swift package -j $(JOBS) diagnose-api-breaking-changes "$$base"
	$(SCRIPT_TESTS)
	$(call test-pyramid,sdk)

test-unit-sdk:
	swift test -j $(JOBS) --filter "DurableNetworkingTests|DurableNetworkingTestingTests"
	$(PYTEST) --disable-socket Tools/satmux/relay/tests/unit

test-integration-sdk:
	swift test -j $(JOBS) --filter DurableNetworkingIntegrationTests
	$(PYTEST) Tools/satmux/relay/tests/integration
	set -o pipefail; $(PYTHON) Tools/satmux/vectors.py | diff -u Tests/DurableNetworkingTests/Unit/SatmuxVectors.swift -

PLATFORM ?= ios
SIMULATOR ?=
UI_SCHEME = DurableNetworkingDemo
UI_PLAN = SDK
UI_DESTINATION = $(if $(filter mac,$(PLATFORM)),platform=macOS,id=$(SIMULATOR))
test-ui-sdk:
	xcodebuild test -project Demo/DurableNetworkingDemo.xcodeproj -scheme $(UI_SCHEME) -testPlan $(UI_PLAN) \
		-destination '$(UI_DESTINATION)' -derivedDataPath Demo/build/DerivedData \
		-resultBundlePath Demo/build/ui-$(PLATFORM).xcresult -parallel-testing-enabled NO \
		-retry-tests-on-failure -test-iterations 2 -jobs $(JOBS)

lint: lint-sdk lint-workflows
all-tests: test-unit-sdk test-integration-sdk test-ui-sdk
