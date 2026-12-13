"""Audit tracked Ruby lockfiles against explicit advisory exceptions."""

import datetime
import json
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
POLICY = ROOT / ".github/security/ruby-exceptions.json"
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
        require(bool(entry["version"]), f"Missing version: {key}")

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
        if Path(path).name == "Gemfile.lock"
    )


def audit(manifest):
    result = subprocess.run(
        [
            "bundle-audit",
            "check",
            "--no-update",
            "--format",
            "json",
        ],
        cwd=(ROOT / manifest).parent,
        capture_output=True,
        text=True,
        timeout=120,
    )

    if result.stderr:
        print(result.stderr, file=sys.stderr)

    require(
        result.returncode in (0, 1),
        f"Ruby audit failed: {manifest}",
    )

    report = json.loads(result.stdout)

    require(
        report.get("version") == "0.9.3",
        "Unexpected bundler-audit version",
    )

    findings = report["results"]
    require(isinstance(findings, list), "Invalid Ruby audit results")

    require(
        result.returncode == (1 if findings else 0),
        f"Inconsistent Ruby audit exit status: {manifest}",
    )

    return findings


def inspect(manifest, findings, policy, used):
    for finding in findings:
        require(
            finding["type"] == "unpatched_gem",
            f"Unexpected audit finding: {finding['type']}",
        )

        gem = finding["gem"]
        advisory = finding["advisory"]

        key = (
            manifest,
            gem["name"],
            advisory["id"],
        )

        exception = policy.get(key)

        require(exception is not None, f"Unapproved advisory: {key}")

        require(
            gem["version"] == exception["version"],
            f"Exception version changed: {key}",
        )

        require(
            advisory["criticality"] == exception["severity"],
            f"Exception severity changed: {key}",
        )

        used.add(key)

        print(
            f"EXCEPTION {gem['name']} {gem['version']} "
            f"{advisory['id']} expires={exception['expires']}"
        )


def main():
    policy = load_policy()
    locks = tracked_lockfiles()
    require(bool(locks), "No tracked Ruby lockfiles found")

    subprocess.run(
        ["bundle-audit", "update"],
        cwd=ROOT,
        check=True,
        timeout=180,
    )

    used = set()

    for manifest in locks:
        print(f"\n=== {manifest} ===", flush=True)
        findings = audit(manifest)
        inspect(manifest, findings, policy, used)

    require(
        used == set(policy),
        f"Unused exceptions; review and remove: {set(policy) - used}",
    )

    print(f"\nPASS: audited {len(locks)} Ruby lockfiles")
    print(f"Explicit advisory exceptions: {len(used)}")


if __name__ == "__main__":
    try:
        main()
    except (
        ValueError, KeyError, TypeError, OSError,
        subprocess.SubprocessError,
    ) as error:
        print(f"FAIL: {error}", file=sys.stderr)
        sys.exit(1)
