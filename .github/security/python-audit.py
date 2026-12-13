"""Audit Python qualification and SDK packaging dependencies."""

import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


def audit(requirements):
    subprocess.run(
        [
            sys.executable,
            "-m",
            "pip_audit",
            "--strict",
            "--requirement",
            str(requirements),
        ],
        cwd=ROOT,
        check=True,
        timeout=240,
    )


def main():
    print("=== MCP Python qualification ===", flush=True)

    audit(
        ROOT / "crates/cribra-mcp/qualification/python/requirements.txt"
    )

    print("=== Python SDK build dependencies ===", flush=True)

    manifest = ROOT / "bindings/python/pyproject.toml"

    with manifest.open("rb") as file:
        project = tomllib.load(file)

    requirements = (
        project["build-system"]["requires"]
        + project["project"]["dependencies"]
    )

    for dependencies in project["project"].get(
        "optional-dependencies", {}
    ).values():
        requirements.extend(dependencies)

    if not requirements:
        raise ValueError("Missing Python build requirements")

    with tempfile.TemporaryDirectory(
        prefix="cribra-python-audit-"
    ) as directory:
        path = Path(directory) / "requirements.txt"
        path.write_text("\n".join(requirements) + "\n")
        audit(path)

    print("\nPASS: Python dependency audit")


if __name__ == "__main__":
    try:
        main()
    except (
        ValueError, KeyError, TypeError, OSError,
        subprocess.SubprocessError,
    ) as error:
        print(f"FAIL: {error}", file=sys.stderr)
        sys.exit(1)
