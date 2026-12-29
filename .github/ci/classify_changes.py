#!/usr/bin/env python3
"""Classify repository changes into deterministic CI qualification categories."""

import json
import sys
from pathlib import PurePosixPath


CATEGORIES = (
    "Website",
    "Swift DocC",
    "Rust native",
    "Native C ABI",
    "MSRV",
    "WASM",
    "MCP",
    "Swift bindings",
    "Kotlin bindings",
    "React Native",
    "TypeScript",
    "Cribra Guard",
    "Security audits: Rust",
    "Security audits: npm",
    "Security audits: Ruby",
    "Security audits: Python",
    "Full qualification",
)

INPUT_KEYS = {
    "changes",
    "diff_available",
    "release",
    "manual_full_qualification",
}
STATUSES = {
    "added": "added",
    "modified": "modified",
    "deleted": "deleted",
    "removed": "deleted",
    "renamed": "renamed",
    "copied": "copied",
    "changed": "modified",
}


def _full_plan(reason, errors=(), changes=()):
    reasons = [reason] if isinstance(reason, str) else list(reason)
    return {
        "schema_version": 1,
        "full_qualification": True,
        "qualifications": ["Full qualification"],
        "reasons": reasons,
        "errors": list(errors),
        "changes": list(changes),
    }


def _normalize_path(value):
    if not isinstance(value, str) or not value:
        raise ValueError("path must be a non-empty string")
    if "\0" in value or "\\" in value or value.startswith("/"):
        raise ValueError(f"ambiguous repository path: {value!r}")

    parts = value.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise ValueError(f"ambiguous repository path: {value!r}")
    return PurePosixPath(*parts).as_posix()


def _reject_duplicate_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _add(categories, *values):
    categories.update(values)


def _is_under(path, prefix):
    return path == prefix or path.startswith(prefix + "/")


def _full_reason(path):
    name = PurePosixPath(path).name
    if _is_under(path, ".github"):
        return "ci_infrastructure"
    if path in {"Cargo.toml", "Cargo.lock"} or _is_under(path, ".cargo"):
        return "shared_cargo"
    if path in {"justfile", "Makefile"}:
        return "ci_infrastructure"
    if name in {
        "rust-toolchain",
        "rust-toolchain.toml",
        ".nvmrc",
        ".node-version",
        ".ruby-version",
        ".python-version",
        "global.json",
        "gradle-wrapper.properties",
    }:
        return "toolchain_change"
    return None


def _component_categories(path):
    categories = set()

    if _is_under(path, "website"):
        _add(categories, "Website")
    if (
        _is_under(path, "bindings/swift")
        or _is_under(path, "crates/cribra-uniffi")
        or _is_under(path, "src")
    ):
        _add(categories, "Swift DocC")

    if (
        _is_under(path, "src")
        or _is_under(path, "crates/cribra-cli")
        or _is_under(path, "crates/cribra-capi")
        or _is_under(path, "crates/cribra-mcp")
        or _is_under(path, "crates/cribra-uniffi")
        or _is_under(path, "crates/cribra-wasm")
        or _is_under(path, "examples")
        or _is_under(path, "benches")
    ):
        _add(categories, "Rust native", "MSRV")

    if _is_under(path, "src"):
        _add(
            categories,
            "Native C ABI",
            "WASM",
            "MCP",
            "Swift bindings",
            "Kotlin bindings",
            "React Native",
            "TypeScript",
            "Cribra Guard",
        )
    if _is_under(path, "crates/cribra-capi") or _is_under(path, "include"):
        _add(categories, "Native C ABI")
    if _is_under(path, "crates/cribra-wasm"):
        _add(categories, "WASM", "TypeScript", "Cribra Guard")
    if _is_under(path, "crates/cribra-mcp"):
        _add(categories, "MCP")
    if _is_under(path, "crates/cribra-uniffi"):
        _add(categories, "Swift bindings", "Kotlin bindings")
    if _is_under(path, "bindings/swift"):
        _add(categories, "Swift bindings")
    if _is_under(path, "bindings/kotlin"):
        _add(categories, "Kotlin bindings")
    if _is_under(path, "packages/cribra-react-native"):
        _add(categories, "React Native")
    if _is_under(path, "packages/cribra-react-native/tools/oracle"):
        _add(categories, "Rust native", "MSRV")
    if _is_under(path, "packages/cribra"):
        _add(categories, "TypeScript")
    if _is_under(path, "packages/cribra-guard"):
        _add(categories, "Cribra Guard")

    return categories


def _dependency_audit_categories(path):
    categories = set()
    name = PurePosixPath(path).name

    if name in {"Cargo.toml", "Cargo.lock"}:
        _add(categories, "Security audits: Rust")
    if name in {
        "package.json",
        "package-lock.json",
        "npm-shrinkwrap.json",
        "pnpm-lock.yaml",
        "yarn.lock",
    }:
        _add(categories, "Security audits: npm")
    if name.startswith("Gemfile") or name.endswith(".gemfile"):
        _add(categories, "Security audits: Ruby")
    if (
        name == "pyproject.toml"
        or name in {
            "Pipfile",
            "Pipfile.lock",
            "poetry.lock",
            "build-requirements.txt",
        }
        or (name.startswith("requirements") and name.endswith(".txt"))
    ):
        _add(categories, "Security audits: Python")

    return categories


def _standalone_dependency_path(path):
    return path in {
        "bindings/python/requirements-build.txt",
        "bindings/python/build-requirements.txt",
        "bindings/python/pyproject.toml",
    }


def _path_categories(path):
    if _full_reason(path):
        return None

    categories = _component_categories(path)
    audit_categories = _dependency_audit_categories(path)

    if audit_categories:
        if not categories and not _standalone_dependency_path(path):
            return None
        categories.update(audit_categories)

    return categories or None


def classify(payload):
    """Return a plan and an exit status; all unusable inputs select full CI."""
    if not isinstance(payload, dict):
        return _full_plan("invalid_input", ["input must be a JSON object"]), 2
    if set(payload) != INPUT_KEYS:
        return _full_plan(
            "invalid_input",
            ["input must contain exactly: " + ", ".join(sorted(INPUT_KEYS))],
        ), 2
    if not all(
        isinstance(payload[key], bool)
        for key in ("diff_available", "release", "manual_full_qualification")
    ):
        return _full_plan("invalid_input", ["input flags must be booleans"]), 2
    if payload["release"] or payload["manual_full_qualification"]:
        reason = "release" if payload["release"] else "manual_full_qualification"
        return _full_plan(reason), 0
    if not payload["diff_available"]:
        return _full_plan("diff_unavailable"), 2

    changes = payload["changes"]
    if not isinstance(changes, list) or not changes:
        return _full_plan("ambiguous_changes", ["changes must be a non-empty list"]), 2

    all_categories = set()
    full_reasons = set()
    classified_changes = []
    errors = []
    for index, change in enumerate(changes):
        if not isinstance(change, dict):
            errors.append(f"change {index} must be an object")
            continue
        allowed = {"status", "path", "previous_path"}
        if set(change) - allowed or not {"status", "path"} <= set(change):
            errors.append(f"change {index} has an invalid shape")
            continue
        status = change["status"]
        if not isinstance(status, str) or status not in STATUSES:
            errors.append(f"change {index} has an unknown status")
            continue
        if status == "renamed" and "previous_path" not in change:
            errors.append(f"change {index} rename has no previous_path")
            continue
        if status != "renamed" and "previous_path" in change:
            errors.append(f"change {index} has an unexpected previous_path")
            continue

        try:
            path = _normalize_path(change["path"])
            previous = (
                _normalize_path(change["previous_path"])
                if "previous_path" in change
                else None
            )
        except ValueError as error:
            errors.append(f"change {index}: {error}")
            continue

        paths = [path]
        if status == "renamed":
            paths.append(previous)

        path_categories = set()
        unknown_paths = []
        for changed_path in paths:
            full_reason = _full_reason(changed_path)
            if full_reason:
                full_reasons.add(full_reason)
                continue
            matched = _path_categories(changed_path)
            if matched is None:
                unknown_paths.append(changed_path)
            else:
                path_categories.update(matched)
        all_categories.update(path_categories)
        classified_changes.append({
            "status": STATUSES[status],
            "path": path,
            "previous_path": previous,
            "qualifications": [
                category for category in CATEGORIES
                if category in path_categories
            ],
            "unknown_paths": unknown_paths,
        })

    if errors:
        return _full_plan(
            "classification_error",
            sorted(errors),
            sorted(
                classified_changes,
                key=lambda item: (
                    item["path"],
                    item["previous_path"] or "",
                    item["status"],
                ),
            ),
        ), 2

    classified_changes.sort(
        key=lambda item: (
            item["path"],
            item["previous_path"] or "",
            item["status"],
        )
    )

    if full_reasons:
        return _full_plan(
            sorted(full_reasons),
            changes=classified_changes,
        ), 0

    unknown = [
        item["path"]
        for item in classified_changes
        if item["unknown_paths"]
    ]
    if unknown:
        return _full_plan(
            "unknown_path",
            [f"unclassified path: {path}" for path in sorted(set(unknown))],
            classified_changes,
        ), 0

    ordered = [category for category in CATEGORIES if category in all_categories]
    return {
        "schema_version": 1,
        "full_qualification": False,
        "qualifications": ordered,
        "reasons": [],
        "errors": [],
        "changes": classified_changes,
    }, 0


def main():
    try:
        payload = json.load(
            sys.stdin,
            object_pairs_hook=_reject_duplicate_keys,
        )
    except (json.JSONDecodeError, UnicodeDecodeError, ValueError) as error:
        plan = _full_plan("invalid_json", [str(error)])
        print(json.dumps(plan, sort_keys=True))
        return 2

    plan, exit_code = classify(payload)
    print(json.dumps(plan, sort_keys=True))
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
