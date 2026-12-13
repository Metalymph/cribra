"""Audit tracked npm lockfiles against explicit advisory exceptions."""

import datetime
import json
import re
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
POLICY = ROOT / ".github/security/npm-exceptions.json"
TODAY = datetime.datetime.now(datetime.timezone.utc).date()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def load_policy():
    entries = json.loads(POLICY.read_text())
    require(isinstance(entries, list), "Invalid exception policy")

    policy = {}

    for entry in entries:
        key = (
            entry["manifest"],
            entry["package"],
            entry["advisory"],
        )

        require(key not in policy, f"Duplicate exception: {key}")
        require(bool(entry["reason"].strip()), f"Missing reason: {key}")
        require(bool(entry["installed"]), f"Missing version scope: {key}")

        expiry = datetime.date.fromisoformat(entry["expires"])
        require(TODAY <= expiry, f"Expired exception: {key}")

        policy[key] = entry

    return policy


def tracked_lockfiles():
    result = subprocess.check_output(
        ["git", "ls-files", "-z"],
        cwd=ROOT,
    )

    return sorted(
        path for path in result.decode().split("\0")
        if Path(path).name == "package-lock.json"
    )


def audit(manifest):
    result = subprocess.run(
        [
            "npm", "audit",
            "--package-lock-only",
            "--ignore-scripts",
            "--json",
        ],
        cwd=(ROOT / manifest).parent,
        capture_output=True,
        text=True,
        timeout=180,
    )

    if result.stderr:
        print(result.stderr, file=sys.stderr)

    require(
        result.returncode in (0, 1),
        f"npm audit failed: {manifest}",
    )

    report = json.loads(result.stdout)

    require("error" not in report, f"Audit error: {manifest}")
    require(
        report.get("auditReportVersion") == 2,
        f"Unsupported npm audit schema: {manifest}",
    )

    vulnerabilities = report["vulnerabilities"]
    require(isinstance(vulnerabilities, dict), "Invalid vulnerabilities")

    total = report["metadata"]["vulnerabilities"]["total"]

    require(
        total == len(vulnerabilities),
        f"Inconsistent report total: {manifest}",
    )

    require(
        result.returncode == 0 if total == 0 else result.returncode == 1,
        f"Inconsistent audit exit status: {manifest}",
    )

    return vulnerabilities


def inspect(manifest, vulnerabilities, policy, used):
    lock = json.loads((ROOT / manifest).read_text())
    packages = lock["packages"]

    direct_roots = set()
    edges = {}
    failures = []

    for package, record in vulnerabilities.items():
        require(record["name"] == package, f"Package mismatch: {package}")

        edges[package] = set()
        via = record["via"]

        require(
            isinstance(via, list) and bool(via),
            f"Missing advisory information: {package}",
        )

        for item in via:
            if isinstance(item, str):
                edges[package].add(item)
                continue

            require(isinstance(item, dict), "Invalid advisory entry")

            url = item.get("url", "")

            match = re.fullmatch(
                r"https://github\.com/advisories/(GHSA-[a-z0-9-]+)",
                url,
            )

            if not match:
                failures.append(f"Unrecognized advisory: {package}: {url}")
                continue

            advisory = match.group(1)
            key = (manifest, package, advisory)

            direct_roots.add(package)

            exception = policy.get(key)

            if exception is None:
                failures.append(f"Unapproved advisory: {key}")
                continue

            used.add(key)

            require(
                item["name"] == package
                and item["dependency"] == package,
                f"Advisory package mismatch: {key}",
            )

            require(
                item["severity"] == exception["severity"],
                f"Advisory severity changed: {key}",
            )

            installed = {
                node: packages[node]["version"]
                for node in record["nodes"]
            }

            require(
                installed == exception["installed"],
                f"Exception version or installation scope changed: {key}",
            )

            print(
                f"EXCEPTION {package} {advisory} "
                f"expires={exception['expires']}"
            )

    # Resolve propagated metavulnerabilities, including cycles,
    # without treating an unexplained dependency as acceptable.
    reachable = set(direct_roots)

    for package, dependencies in edges.items():
        for dependency in dependencies:
            require(
                dependency in vulnerabilities,
                f"Unresolved vulnerability edge: {package} -> {dependency}",
            )

    while True:
        expanded = reachable | {
            package
            for package, dependencies in edges.items()
            if dependencies & reachable
        }

        if expanded == reachable:
            break

        reachable = expanded

    for package in vulnerabilities.keys() - reachable:
        failures.append(f"Unexplained vulnerability: {package}")

    return failures


def main():
    policy = load_policy()
    locks = tracked_lockfiles()

    require(bool(locks), "No tracked npm lockfiles found")

    used = set()
    failures = []

    for manifest in locks:
        print(f"\n=== {manifest} ===", flush=True)

        try:
            vulnerabilities = audit(manifest)

            failures.extend(
                inspect(manifest, vulnerabilities, policy, used)
            )

            print(f"Reported package entries: {len(vulnerabilities)}")

        except (
            ValueError, KeyError, TypeError, OSError,
            subprocess.SubprocessError,
        ) as error:
            failures.append(f"{manifest}: {error}")

    for key in policy.keys() - used:
        failures.append(f"Unused exception; review and remove: {key}")

    if failures:
        for failure in failures:
            print(f"FAIL: {failure}", file=sys.stderr)

        return 1

    print(f"\nPASS: audited {len(locks)} npm lockfiles")
    print(f"Explicit advisory exceptions: {len(used)}")

    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (
        ValueError, KeyError, TypeError, OSError,
        subprocess.SubprocessError,
    ) as error:
        print(f"FAIL: {error}", file=sys.stderr)
        sys.exit(1)
