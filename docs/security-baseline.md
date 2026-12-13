# Dependency Security Baseline

Baseline date: 2026-12-13.

## Scope

This document records the dependency security hardening completed
before the Cribra 1.0 dependency reduction phase.

It is a point-in-time qualification record, not a guarantee that
the project or its dependencies contain no vulnerabilities.

## Audit Coverage

| Ecosystem | Audited scope |
| --- | --- |
| Rust | Primary workspace and RN qualification oracle |
| npm | Six tracked package lockfiles |
| RubyGems | RN consumer Gemfile.lock |
| Python | MCP qualification and SDK packaging dependencies |

The audit infrastructure is implemented in `.github/security/`
and executed by `.github/workflows/security.yml`.

The security policy has 27 deterministic regression tests.

Dependabot version update coverage includes Cargo, npm,
Bundler, pip and GitHub Actions.

## Remaining Upstream Blockers

| Advisory | Package | Installed | Scope |
| --- | --- | --- | --- |
| GHSA-c6wh-w8c3-cv3g | glob | 7.2.3 | RN consumer tooling |
| GHSA-4x64-245j-54h4 | css-what | 7.0.0 | Website tooling |
| GHSA-2xp8-p559-r942 | css-what | 7.0.0 | Website tooling |
| GHSA-9j36-46c5-8qff | css-what | 7.0.0 | Website tooling |
| GHSA-8474-xrp6-wh69 | activesupport | 7.2.4 | CocoaPods qualification |

### glob

The installed version is constrained by React Native qualification
dependencies, including Jest and ESLint tooling.

The affected dependency is absent from the audited production-only
npm dependency graph.

A compatible upstream update is required. No forced major-version
override has been introduced.

### css-what

The remaining affected instances belong to the website dependency
graph through Astro, SVGO and css-select.

The TypeScript qualification dependency on css-what was eliminated
by removing html-webpack-plugin and its unnecessary dependency subtree.

That change reduced the qualification lockfile from 171 to 140
package entries, with no additional dependencies.

### ActiveSupport

CocoaPods Core 1.17.0 constrains ActiveSupport below version 8.

The affected dependency belongs to iOS qualification tooling,
not a Rails application server operated by Cribra.

This limits the expected exposure but does not establish that
the vulnerable code is unreachable in every tooling scenario.

## Exception Policy

The authoritative CI exception definitions are:

- `.github/security/npm-exceptions.json`
- `.github/security/ruby-exceptions.json`

The initial exceptions expire on 2027-01-12.

Exceptions must be reviewed when upstream constraints change,
when an advisory changes or when its expiration is reached.

Dependabot alerts must remain visible.

## Required Checks

The main branch ruleset requires:

- Linux full gate;
- macOS and Windows tests;
- WASM qualification;
- Rust 1.97 MSRV qualification;
- Native C ABI qualification on Linux, macOS and Windows;
- MCP gate;
- RustSec, npm, RubyGems and Python dependency audits;
- security policy regression tests.

The ruleset does not permit bypass actors.

## Known Limitations

- Dependency databases are updated independently and may disagree.
- Python transitive dependency resolution is not fully locked.
- Audit tool transitive dependencies are not fully locked.
- Automated dependency auditing does not prove exploitability,
  semantic correctness or absence of unknown vulnerabilities.
- The basic-toml unmaintained warning remains a dependency
  reduction candidate.
- CodeQL remains an additional security signal rather than
  a mandatory status check.

## Follow-up

The Cribra 1.0 dependency reduction phase should reduce unnecessary
dependencies and binding infrastructure while preserving existing
security invariants and cross-language semantic parity.

Dependency graph size, compiled artifact size and runtime
performance must be evaluated separately.
