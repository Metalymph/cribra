---
title: Getting started
description: Add Cribra to a Rust application, scan caller-owned text, and choose an integration.
order: 1
---

## Add the Rust crate

Cribra Core 0.7.2 is published on crates.io according to the repository's [compatibility audit](https://github.com/Metalymph/cribra/blob/main/docs/COMPATIBILITY.md). The crate requires Rust 1.97 or newer.

```toml title="Cargo.toml"
[dependencies]
cribra = "0.7.2"
```

The default configuration is **Flow**, with transformations enabled. **Core** uses `default-features = false`; **Fuse** adds `features = ["serde", "parallel"]` to the default configuration. These names describe Rust feature combinations, not Cargo features named `core`, `flow`, or `fuse`.

## Scan your first source

This excerpt comes from the runnable [scan_basic example](https://github.com/Metalymph/cribra/blob/main/examples/scan_basic.rs). The custom prefix and input are synthetic.

```rust
use cribra::{Rule, Scanner, Severity};

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let scanner = Scanner::builder()
        .rule(Rule::prefix("acme.api-key", "acme_live_", Severity::Critical))
        .build()?;

    let results = scanner.scan([("config.env", "ACME_API_KEY=acme_live_7f3a91\n")]);
    for (source, finding) in results.findings() {
        println!("{source}: {}", finding.rule_id());
    }
    Ok(())
}
```

For built-in detection, use `Scanner::default()`. Financial and personal catalogs are opt-in; see the [financial review example](https://github.com/Metalymph/cribra/blob/main/examples/financial_review.rs) for explicit catalog composition.

Your application supplies source identifiers and text. Cribra performs synchronous processing without filesystem discovery, network access, or an async runtime.

## Use the CLI from this repository

```sh
cargo install --path crates/cribra-cli   # installs the `cribra` executable
cargo build -p cribra-cli                # or run target/debug/cribra
target/debug/cribra scan examples/fixtures/inputs/credentials.env --format json
```

Run these commands from the repository root. On Windows, the executable is `target/debug/cribra.exe`. A successful scan exits with code 0 even when it finds sensitive data or review candidates; applications choose their own failure policy. `cribra-cli` is not published to crates.io, so `cargo install cribra-cli` is not a registry path at this audit. The verified Cargo installation paths are the source-checkout commands above.

## Use the MCP server

`cribra-mcp` 0.1.1 is published as a native stdio server and a tool integration, not a language binding. Download the archive for your target from the [`cribra-mcp-v0.1.1` release](https://github.com/Metalymph/cribra/releases/tag/cribra-mcp-v0.1.1), verify `SHA256SUMS`, and configure the host with the absolute executable path:

```sh
tar -xzf cribra-mcp-0.1.1-<target>.tar.gz
./cribra-mcp-0.1.1-<target>/cribra-mcp --version
```

The server exposes `cribra_scan` and `cribra_transform` over local stdio. It has no HTTP transport, network access, filesystem discovery or persistent storage. See the [MCP integration guide](/docs/integration-mcp/) for the four actively supported targets, checksums, Claude Desktop/Claude Code/Codex/OpenCode configuration, the design-only Copilot Actions proposal, protocol versions, the M3 **PARTIAL PASS** verdict, M4 distribution **PASS**, and the overall DX **PARTIAL PASS** verdict.

## Choose another language

The [bindings matrix](/bindings/) separates source availability, capability coverage, qualification, and distribution. The Swift Fuse 0.7.2 SwiftPM package is published and remotely qualified; Python and Kotlin/JVM consumers are implemented, but their local or CI artifacts do not establish registry publication.

TypeScript is implemented against the WebAssembly backend as the approved but unpublished `@metalymph/cribra@0.1.0` package. It is not available from npm yet; use the [TypeScript quick start](/docs/typescript/) for a local source or tarball installation.

Continue with [core concepts](/docs/core-concepts/), [transformations](/docs/transformations/), and [scanning modes](/docs/scanning-modes/). Detailed build prerequisites live in the repository's [getting-started guide](https://github.com/Metalymph/cribra/blob/main/docs/GETTING_STARTED.md).
