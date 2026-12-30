# CI change classifier

`classify_changes.py` reads one JSON object from standard input and writes a
stable, machine-readable qualification plan to standard output. Its input has
exactly these fields:

```json
{
  "diff_available": true,
  "release": false,
  "manual_full_qualification": false,
  "changes": [
    {"status": "modified", "path": "website/package-lock.json"},
    {
      "status": "renamed",
      "path": "packages/cribra/new.ts",
      "previous_path": "packages/cribra/old.ts"
    }
  ]
}
```

Change statuses are `added`, `modified`, `deleted` (also `removed`),
`renamed`, and `copied` (`changed` is treated as modified). Renames classify
both paths. Qualification categories are unioned in a fixed order. Unknown
paths, repository CI/toolchain files, and shared workspace Cargo manifests
select full qualification. Invalid input or an unavailable diff also produces
a full plan and exits nonzero; an unknown but valid path produces a full plan
with a zero exit status. Releases and explicit manual full-qualification
requests always select the full plan.

| Paths | Qualifications |
| --- | --- |
| `website/**` | Website; npm audit for dependency manifests/lockfiles |
| Swift sources/DocC, UniFFI Rust, or shared Rust source | Swift DocC where applicable; Swift binding qualification where applicable |
| `src/**` | Rust native, MSRV, C ABI, WASM, MCP, Swift/Kotlin, React Native, TypeScript, and Cribra Guard |
| C ABI crate/header | Rust native, MSRV, Native C ABI |
| WASM crate | Rust native, MSRV, WASM, TypeScript, Cribra Guard |
| MCP crate | Rust native, MSRV, MCP |
| UniFFI crate | Rust native, MSRV, Swift and Kotlin bindings |
| `bindings/swift/**`, `bindings/kotlin/**` | Matching binding qualification |
| React Native package/consumer | React Native |
| Cribra TypeScript package | TypeScript |
| Cribra Guard package | Cribra Guard |
| Ecosystem manifests and lockfiles under recognized component or standalone paths | Matching security audit, plus path-specific qualification |
| Root Cargo workspace, `.github/**`, toolchain/configuration inputs, unknown paths | Full qualification |

Dependency audit filename matches are supplemental: they are not sufficient to
establish ownership of an unknown repository path. Known component prefixes
(such as `website/**`, the `crates/cribra-*` crates, and package directories)
and explicitly supported standalone manifests (`bindings/python/requirements-build.txt`,
`bindings/python/build-requirements.txt`, and `bindings/python/pyproject.toml`)
may add their matching security audit category. Unmapped dependency manifests,
including nested manifests under otherwise known directories and both sides of
renames, select full qualification.

The non-required
[Qualification shadow](../workflows/qualification-shadow.yml) workflow is manually dispatched on main with an open PR number.
It runs this classifier from the trusted revision and compares its plan
with existing GitHub Actions workflow/job results. It does not skip, trigger, or change any
qualification job. Its implementation and result contract are in
`qualification_gate.py`; run its focused tests with:

```sh
python3 -m unittest discover -s .github/ci -p 'test_*.py'
```

Path-aware job selection remains disabled until the required-check contract
can be migrated safely; see
[PATH_AWARE_CI_MIGRATION.md](PATH_AWARE_CI_MIGRATION.md).
