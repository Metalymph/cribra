# Path-aware CI integration: staged migration

## Status

**HOLD: do not activate selective job routing yet.** The classifier merged by
PR #159 is the only change classifier and remains fail-closed. It is not
connected to workflows by this document.

The active `PR on main` ruleset (`21052746`) strictly requires these 14
status contexts:

```text
wasm32-unknown-unknown
Linux full gate
Test macos-latest
Test windows-latest
RustSec cargo audit
Rust 1.97
npm dependency audit
RubyGems dependency audit
Python dependency audit
Security policy regression tests
Native C ABI (ubuntu-latest)
Native C ABI (macos-latest)
Native C ABI (windows-latest)
Gate
```

These are checks produced by separately triggered workflows today. A workflow
path filter or an ordinary skipped-job condition can make a required context
absent or skipped without explaining whether its qualification was
intentionally unnecessary, misconfigured, cancelled, or never scheduled.
Activating path routing before replacing this contract could leave PRs blocked
or, worse, allow an incomplete qualification plan to appear green.

This PR does not edit the ruleset, branch protection, workflow triggers, or
qualification behavior. No runner-minute savings are claimed for this staged
documentation: the estimated savings in this PR are **0 runner-minutes**.

## Required staged migration

1. **Freeze the check contract.** Keep all 14 contexts above and their
   GitHub Actions integration identity unchanged. Do not add workflow-level
   path filters to required workflows. Inventory every producer and document
   which classifier categories make each context required.
2. **Add a non-routing orchestration stage.** A trusted `pull_request`
   workflow reads the event's changed-file metadata, constructs the exact
   classifier input, invokes `.github/ci/classify_changes.py` once, and
   publishes one immutable plan for all consumers. Never execute PR code in a
   privileged context. Unsupported events, incomplete pagination/diffs,
   malformed paths, classifier errors, and unknown paths select the full plan.
3. **Shadow-validate the plan.** Keep existing workflows fully active while
   comparing planned qualifications against actual results. Cover the
   regression matrix below and verify releases, tags, scheduled security runs,
   and manual full-qualification requests remain full. Do not infer success
   from artifact availability or from a skipped downstream workflow.
4. **Introduce an explicit required-context aggregator.** For every required
   context, record whether it is required by the one published plan and the
   result of its real qualification. A required job that is missing, skipped,
   cancelled, or failed must make the aggregator fail. An intentionally
   unnecessary qualification may be represented as not-required only when the
   classifier plan explicitly excludes it. A failure must never be converted
   to success. The stable required contexts must be emitted on every PR.
5. **Migrate workflow ownership in a separately reviewed change.** Convert
   package workflows to consume the published plan (for example via
   `workflow_call` with typed inputs), preserve the existing check names, and
   retire duplicate PR triggers only after the stable aggregator has been
   exercised on real PRs. Keep protected `push`, release/tag, and scheduled
   security behavior full. Use built-in Actions artifacts/outputs only; do not
   pass an untrusted plan through a privileged workflow.
6. **Obtain branch-ruleset-owner approval before any context migration.** This
   PR makes no ruleset changes. If GitHub cannot preserve the exact required
   context names and publisher identity, stop and request a separately
   approved staged ruleset migration. Add replacement contexts alongside the
   existing ones, verify them on representative PRs, then remove old contexts
   only in that separately approved migration. Never weaken or remove the
   current required checks as part of path-routing activation.

## Qualification routing contract

Use the merged classifier's categories without reimplementing path matching.
The orchestration layer may expand a category into existing workflow jobs, but
all decisions must come from the single classifier output.

| Change class | Required qualification surfaces |
| --- | --- |
| Website source/content | Website build and validation, including Swift-DocC generation and combined-output validation while the current website contract consumes it |
| Website dependency manifest/lockfile | Website and Swift-DocC as above, plus npm dependency audit |
| Shared Rust/Cargo, toolchain, CI infrastructure, unknown/ambiguous path | Full qualification; all current required contexts remain required |
| React Native package | React Native host tests, ABI qualification, and relevant installed-consumer qualification; run Rust/npm audits when recognized dependency inputs changed |
| Swift/UniFFI | Existing Swift-DocC and Swift Apple integration when their inputs require it, plus matching Swift/Kotlin consumer qualification |
| C ABI | Native C ABI Linux, macOS, and Windows host/consumer qualification; preserve shared Rust/MSRV checks when classified |
| Component dependency manifest | Its component qualification and matching security audit |
| Rename across components | Union the old and new path qualifications |
| Release/tag, scheduled security, explicit manual full run | Full qualification |

Reuse equivalent artifacts only when provenance, source SHA, target, and
qualification evidence match. Do not omit the React Native host, ABI, or
relevant consumer checks merely because a package's ordinary unit tests pass.

## Regression and workflow acceptance

Before any routing is activated, add orchestration tests for:

* Website-only and website dependency changes.
* Shared Rust lockfiles, React Native changes, and Swift/C ABI changes.
* Unknown paths/manifests and renames across qualification components.
* Invalid, incomplete, unsupported, or ambiguous classification input.
* Missing, skipped, cancelled, failed, and successful required jobs.
* Release, tag, scheduled-security, and manual full-qualification events.

Validate YAML syntax and the workflow dependency graph with repository
tooling. Hosted validation must show all 14 stable required contexts emitted
on each representative PR; intentionally unnecessary jobs must be visible as
not-required in the aggregator evidence, not silently treated as success.

## Before/after runner selection

| Change class | Current PR behavior | Intended behavior after approved activation |
| --- | --- | --- |
| Website-only | Independently triggered PR workflows; website workflow also generates Swift-DocC | Website + required Swift-DocC contract only; no unrelated native/package matrix |
| Website dependency | Same independent workflow triggers | Website + Swift-DocC + npm audit |
| Shared Rust/Cargo | Full native and package coverage | Full qualification |
| React Native package | Existing PR-triggered workflows are not driven by one shared plan | React Native host + ABI + relevant consumer/audit jobs only |
| Swift/C ABI | Existing PR-triggered workflows are not driven by one shared plan | Matching DocC/Swift consumer or C ABI host/consumer jobs |
| Unknown, toolchain, CI, or ambiguous change | Existing PR-triggered workflows; some component triggers use their own path lists | Full qualification |
| Release/tag/schedule | Existing release and scheduled security behavior | Full qualification, unchanged |

Savings cannot be responsibly estimated until the shadow plan is compared
against actual PR job durations and the exact checks to be retired are known.
This staged PR does not claim projected savings.
