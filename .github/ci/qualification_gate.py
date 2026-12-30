#!/usr/bin/env python3
"""Build and aggregate a read-only shadow qualification plan."""

import html
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

from classify_changes import CATEGORIES, classify


def _job(workflow, workflow_file, name):
    return {
        "workflow": workflow,
        "workflow_file": ".github/workflows/" + workflow_file,
        "job": name,
    }


_CI = "ci.yml"
_SECURITY = "security.yml"
_MCP = "mcp.yml"
_UNIFFI = "uniffi.yml"
_TS = "typescript.yml"

REQUIRED_CONTEXT_JOBS = (
    _job("WASM", "wasm.yml", "wasm32-unknown-unknown"),
    _job("CI", _CI, "Linux full gate"),
    _job("CI", _CI, "Test macos-latest"),
    _job("CI", _CI, "Test windows-latest"),
    _job("Security", _SECURITY, "RustSec cargo audit"),
    _job("MSRV", "msrv.yml", "Rust 1.97"),
    _job("Security", _SECURITY, "npm dependency audit"),
    _job("Security", _SECURITY, "RubyGems dependency audit"),
    _job("Security", _SECURITY, "Python dependency audit"),
    _job("Security", _SECURITY, "Security policy regression tests"),
    _job("CI", _CI, "Native C ABI (ubuntu-latest)"),
    _job("CI", _CI, "Native C ABI (macos-latest)"),
    _job("CI", _CI, "Native C ABI (windows-latest)"),
    _job("MCP", _MCP, "Gate"),
)

_CI_NATIVE = (
    _job("CI", _CI, "Linux full gate"),
    _job("CI", _CI, "Native Linux ARM64 qualification"),
    _job("CI", _CI, "Linux RISC-V 64 qualification (QEMU)"),
    _job("CI", _CI, "Test macos-latest"),
    _job("CI", _CI, "Test windows-latest"),
)
_C_ABI = tuple(
    _job("CI", _CI, f"Native C ABI ({platform})")
    for platform in ("ubuntu-latest", "macos-latest", "windows-latest")
)
_MCP_PACKAGED = tuple(
    _job("MCP", _MCP, f"Packaged {target}")
    for target in (
        "x86_64-unknown-linux-gnu",
        "aarch64-unknown-linux-gnu",
        "aarch64-apple-darwin",
        "x86_64-apple-darwin",
        "x86_64-pc-windows-msvc",
    )
)
_TS_JOBS = (
    _job("TypeScript", _TS, "Producer (packed artifacts)"),
    *(
        _job("TypeScript", _TS, f"Node {version} consumer")
        for version in ("22", "24", "26")
    ),
    _job("TypeScript", _TS, "TypeScript consumer"),
    *(
        _job("TypeScript", _TS, f"Browser {browser}")
        for browser in ("Chrome", "Chromium", "Firefox", "WebKit")
    ),
    _job("TypeScript", _TS, "Bundlers"),
)

WEBSITE_DOCC = _job(
    "Website Swift-DocC",
    "website-swift-docc.yml",
    "Build and validate website with Swift-DocC",
)

QUALIFICATION_JOBS = {
    "Website": (WEBSITE_DOCC,),
    "Swift DocC": (WEBSITE_DOCC,),
    "Rust native": _CI_NATIVE,
    "Native C ABI": _C_ABI,
    "MSRV": (_job("MSRV", "msrv.yml", "Rust 1.97"),),
    "WASM": (_job("WASM", "wasm.yml", "wasm32-unknown-unknown"),),
    "MCP": (
        _job("MCP", _MCP, "Gate"),
        _job("MCP", _MCP, "Rust 1.97"),
        *_MCP_PACKAGED,
    ),
    "Swift bindings": (
        _job("UniFFI", _UNIFFI, "UniFFI Rust profiles"),
        _job("UniFFI", _UNIFFI, "Swift Apple integration"),
    ),
    "Kotlin bindings": tuple(
        _job("UniFFI Kotlin JVM", "uniffi-kotlin.yml", f"Kotlin JVM / {platform}")
        for platform in ("macos-arm64", "linux-x86_64", "windows-x86_64")
    ),
    "TypeScript": _TS_JOBS,
    "Cribra Guard": (
        _job(
            "Cribra Guard",
            "cribra-guard.yml",
            "Chromium MV3 Flow qualification",
        ),
    ),
    "Security audits: Rust": (
        _job("Security", _SECURITY, "RustSec cargo audit"),
    ),
    "Security audits: npm": (
        _job("Security", _SECURITY, "npm dependency audit"),
    ),
    "Security audits: Ruby": (
        _job("Security", _SECURITY, "RubyGems dependency audit"),
    ),
    "Security audits: Python": (
        _job("Security", _SECURITY, "Python dependency audit"),
    ),
}

_UNAVAILABLE_QUALIFICATIONS = {
    "React Native": {
        "reason": "no existing Actions job reports React Native qualification",
        "commands": [
            "npm run typecheck --prefix packages/cribra-react-native",
            "npm run test:abi --prefix packages/cribra-react-native",
            "npm run test:host --prefix packages/cribra-react-native",
            "npm test --prefix packages/cribra-react-native/consumer",
        ],
    },
}

_CATALOG = {
    (job["workflow_file"], job["workflow"], job["job"])
    for jobs in QUALIFICATION_JOBS.values()
    for job in jobs
}
_CATALOG.update(
    (job["workflow_file"], job["workflow"], job["job"])
    for job in REQUIRED_CONTEXT_JOBS
)

# The ruleset contains 14 names, but "Rust 1.97" is emitted by both MSRV and
# MCP. Track both workflow-qualified identities so a same-name result cannot
# hide a missing or failed producer.
_FULL_JOBS = tuple(
    sorted(
        {
            (job["workflow_file"], job["workflow"], job["job"]): job
            for job in (
                *REQUIRED_CONTEXT_JOBS,
                _job("MCP", "mcp.yml", "Rust 1.97"),
            )
        }.values(),
        key=lambda job: (job["workflow_file"], job["workflow"], job["job"]),
    )
)

_SHA_RE = re.compile(r"^[0-9a-fA-F]{40}$")
_REPOSITORY_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_MAX_PAGES = 100


class GateError(Exception):
    """Raised when a shadow gate input cannot be safely interpreted."""


def _identity_key(job):
    return (job["workflow_file"], job["workflow"], job["job"])


def _full_classification(reason, errors=()):
    return {
        "schema_version": 1,
        "full_qualification": True,
        "qualifications": ["Full qualification"],
        "reasons": [reason],
        "errors": list(errors),
        "changes": [],
    }


def build_plan(
    classification,
    expected_sha,
    event="pull_request",
    expected_workflow_ids=None,
    pull_number=None,
    base_sha=None,
):
    """Build a stable, workflow-qualified plan from classifier output."""
    plan_errors = []
    if not isinstance(expected_sha, str) or not _SHA_RE.fullmatch(expected_sha):
        plan_errors.append("expected commit SHA is invalid")
        expected_sha = expected_sha if isinstance(expected_sha, str) else ""
        invalid_sha = True
    else:
        invalid_sha = False

    if event != "pull_request":
        classification = _full_classification("unsupported_event")
    elif not isinstance(classification, dict):
        classification = _full_classification(
            "invalid_classification",
            ["classifier result must be an object"],
        )
    elif (
        classification.get("schema_version") != 1
        or not isinstance(classification.get("qualifications"), list)
        or not isinstance(classification.get("full_qualification"), bool)
    ):
        classification = _full_classification(
            "invalid_classification",
            ["classifier result has an unsupported shape"],
        )

    qualifications = classification["qualifications"]
    unknown = sorted(
        {
            category
            for category in qualifications
            if not isinstance(category, str)
            or (
                category != "Full qualification"
                and category not in QUALIFICATION_JOBS
                and category not in _UNAVAILABLE_QUALIFICATIONS
            )
        },
        key=str,
    )
    full = (
        classification["full_qualification"]
        or bool(unknown)
        or invalid_sha
        or "Full qualification" in qualifications
    )
    if invalid_sha:
        classification = _full_classification(
            "invalid_commit_sha",
            ["expected commit SHA is invalid"],
        )
    if unknown:
        plan_errors.append("unknown qualification category")
        classification = _full_classification(
            "unknown_qualification",
            [f"unmapped qualification: {category}" for category in unknown],
        )

    selected = set()
    coverage_gaps = []
    if full:
        selected.update(_identity_key(job) for job in _FULL_JOBS)
        for jobs in QUALIFICATION_JOBS.values():
            selected.update(_identity_key(job) for job in jobs)
        coverage_gaps.extend(
            {"category": category, **details}
            for category, details in _UNAVAILABLE_QUALIFICATIONS.items()
        )
    else:
        for category in qualifications:
            if category == "Full qualification":
                selected.update(_identity_key(job) for job in _FULL_JOBS)
                full = True
            elif category in _UNAVAILABLE_QUALIFICATIONS:
                gap = {"category": category, **_UNAVAILABLE_QUALIFICATIONS[category]}
                coverage_gaps.append(gap)
            else:
                selected.update(
                    _identity_key(job) for job in QUALIFICATION_JOBS[category]
                )

    if not selected and not coverage_gaps:
        plan_errors.append("classification selected no qualification jobs")
        classification = _full_classification("empty_qualification_plan")
        selected.update(_identity_key(job) for job in _FULL_JOBS)
        full = True

    catalog = {
        _identity_key(job): job
        for jobs in QUALIFICATION_JOBS.values()
        for job in jobs
    }
    catalog.update({_identity_key(job): job for job in _FULL_JOBS})
    required_jobs = [catalog[key] for key in sorted(selected)]
    trusted_ids_supplied = expected_workflow_ids is not None
    expected_workflow_ids = expected_workflow_ids or {}
    workflow_ids = {}
    for job in required_jobs:
        identity = (job["workflow_file"], job["workflow"])
        value = expected_workflow_ids.get(identity)
        if trusted_ids_supplied and (
            not isinstance(value, int) or value <= 0
        ):
            plan_errors.append(
                f"missing trusted workflow ID for {job['workflow']}"
            )
        elif isinstance(value, int) and value > 0:
            workflow_ids["\0".join(identity)] = value

    return {
        "schema_version": 1,
        "event": event,
        "expected_sha": expected_sha,
        "pull_number": pull_number,
        "base_sha": base_sha,
        "full_qualification": full,
        "classification": {
            **classification,
            "full_qualification": full,
            "qualifications": (
                ["Full qualification"]
                if full
                else [
                    category for category in CATEGORIES
                    if category in qualifications
                ]
            ),
        },
        "required_jobs": required_jobs,
        "workflow_ids": workflow_ids,
        "coverage_gaps": sorted(
            coverage_gaps, key=lambda gap: gap["category"]
        ),
        "plan_errors": sorted(set(plan_errors)),
    }


def _metadata_matches(actual, expected):
    return all(actual.get(key) == value for key, value in expected.items())


def aggregate(plan, runs):
    """Validate workflow and job results against plan identities and SHA."""
    errors = list(plan.get("plan_errors", ()))
    for gap in plan.get("coverage_gaps", ()):
        errors.append(f"qualification has no workflow identity: {gap['category']}")

    required = {
        _identity_key(job): job
        for job in plan.get("required_jobs", ())
    }
    if not required:
        errors.append("plan has no required workflow jobs")

    runs_by_workflow = {}
    for run in runs:
        identity = (run.get("workflow_file"), run.get("workflow"))
        runs_by_workflow.setdefault(identity, []).append(run)

    required_results = []
    for identity in sorted(required):
        workflow_file, workflow, job_name = identity
        expected_run_identity = (workflow_file, workflow)
        candidates = runs_by_workflow.get(expected_run_identity, [])
        if not candidates:
            wrong_sha = [
                run
                for run in runs
                if (run.get("workflow_file"), run.get("workflow"))
                == expected_run_identity
            ]
            if wrong_sha:
                errors.append(f"incorrect commit for {workflow} / {job_name}")
            else:
                errors.append(f"missing workflow run for {workflow} / {job_name}")
            required_results.append({
                "identity": required[identity],
                "state": "missing",
            })
            continue

        run_ids = {run.get("run_id") for run in candidates}
        if None in run_ids or len(run_ids) != 1:
            errors.append(f"ambiguous workflow run identity for {workflow}")
            required_results.append({
                "identity": required[identity],
                "state": "ambiguous",
            })
            continue

        latest_attempt = max(
            (run.get("attempt") for run in candidates if isinstance(run.get("attempt"), int)),
            default=None,
        )
        current_runs = [
            run for run in candidates if run.get("attempt") == latest_attempt
        ]
        if latest_attempt is None or len(current_runs) != 1:
            errors.append(f"ambiguous workflow attempt for {workflow}")
            required_results.append({
                "identity": required[identity],
                "state": "ambiguous",
            })
            continue

        run = current_runs[0]
        expected_run = {
            "workflow_file": workflow_file,
            "workflow": workflow,
            "head_sha": plan.get("expected_sha"),
            "pr_head_sha": plan.get("expected_sha"),
            "pull_number": plan.get("pull_number"),
            "base_sha": plan.get("base_sha"),
            "event": plan.get("event"),
            "workflow_id": plan.get("workflow_ids", {}).get(
                "\0".join(expected_run_identity)
            ),
        }
        if not isinstance(expected_run["workflow_id"], int):
            errors.append(f"missing trusted workflow ID for {workflow}")
            required_results.append({
                "identity": required[identity],
                "state": "invalid_identity",
            })
            continue
        if not _metadata_matches(run, expected_run):
            errors.append(f"workflow identity mismatch for {workflow}")
            required_results.append({
                "identity": required[identity],
                "state": "invalid_identity",
            })
            continue

        if run.get("status") != "completed":
            errors.append(f"workflow run is incomplete: {workflow}")
            required_results.append({
                "identity": required[identity],
                "state": "incomplete",
            })
            continue

        jobs = [
            job for job in run.get("jobs", ())
            if job.get("name") == job_name
        ]
        if len(jobs) != 1:
            state = "missing" if not jobs else "ambiguous"
            errors.append(f"{state} job result for {workflow} / {job_name}")
            required_results.append({
                "identity": required[identity],
                "state": state,
            })
            continue

        job = jobs[0]
        expected_job = {
            **expected_run,
            "run_id": run.get("run_id"),
            "attempt": latest_attempt,
        }
        if not _metadata_matches(job, expected_job):
            errors.append(f"stale or mismatched job result for {workflow} / {job_name}")
            required_results.append({
                "identity": required[identity],
                "state": "invalid_identity",
            })
            continue

        status = job.get("status")
        conclusion = job.get("conclusion")
        if status != "completed" or conclusion != "success":
            state = conclusion or status or "unknown"
            errors.append(f"required job did not succeed: {workflow} / {job_name} ({state})")
            required_results.append({
                "identity": required[identity],
                "state": state,
            })
            continue

        required_results.append({
            "identity": required[identity],
            "state": "success",
        })

    seen_unrequired = set()
    for run in runs:
        for job in run.get("jobs", ()):
            identity = (
                run.get("workflow_file"),
                run.get("workflow"),
                job.get("name"),
            )
            if identity in required or identity not in _CATALOG or identity in seen_unrequired:
                continue
            seen_unrequired.add(identity)
            required_results.append({
                "identity": {
                    "workflow_file": identity[0],
                    "workflow": identity[1],
                    "job": identity[2],
                },
                "state": "not_required",
            })

    required_results.sort(
        key=lambda result: (
            result["identity"]["workflow_file"],
            result["identity"]["workflow"],
            result["identity"]["job"],
        )
    )
    errors = sorted(set(errors))
    return {
        "schema_version": 1,
        "expected_sha": plan.get("expected_sha"),
        "success": not errors,
        "required_results": required_results,
        "errors": errors,
    }


class GitHub:
    """Small read-only GitHub REST API client using only the standard library."""

    def __init__(self, repository, token):
        if not isinstance(repository, str) or not _REPOSITORY_RE.fullmatch(repository):
            raise GateError("invalid repository identifier")
        if not token:
            raise GateError("GitHub token is missing")
        self.repository = repository
        self.token = token

    def get(self, path, query=None):
        url = "https://api.github.com/repos/" + self.repository + path
        if query:
            url += "?" + urllib.parse.urlencode(query)
        request = urllib.request.Request(
            url,
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": "Bearer " + self.token,
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "cribra-shadow-qualification",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                return json.loads(response.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, UnicodeDecodeError, json.JSONDecodeError) as error:
            raise GateError(f"GitHub API request failed: {type(error).__name__}") from error

    def verify_pull_request(self, number, head_sha, base_sha, count):
        pr = self.get(f"/pulls/{number}")
        if (
            pr.get("number") != number
            or pr.get("state") != "open"
            or (pr.get("head") or {}).get("sha") != head_sha
            or (pr.get("base") or {}).get("sha") != base_sha
            or pr.get("changed_files") != count
        ):
            raise GateError("pull request snapshot changed")

    def verify_run(self, run):
        current = self.get(f"/actions/runs/{run['id']}")
        fields = (
            "id", "workflow_id", "head_sha",
            "run_attempt", "status", "conclusion",
        )
        if any(current.get(key) != run.get(key) for key in fields):
            raise GateError("workflow run snapshot changed")

    def pull_request_changes(self, number, expected_count):
        changes = []
        for page in range(1, _MAX_PAGES + 1):
            result = self.get(
                f"/pulls/{number}/files",
                {"per_page": 100, "page": page},
            )
            if not isinstance(result, list):
                raise GateError("pull request files response is not a list")
            for item in result:
                status = item.get("status")
                path = item.get("filename")
                change = {"status": status, "path": path}
                if status == "renamed":
                    change["previous_path"] = item.get("previous_filename")
                changes.append(change)
            if len(result) < 100:
                break
        else:
            raise GateError("pull request file pagination limit exceeded")
        if len(changes) != expected_count:
            raise GateError("pull request file list is incomplete")
        return changes

    def workflow_runs(self, workflow_id, sha):
        runs = []
        for page in range(1, _MAX_PAGES + 1):
            result = self.get(
                f"/actions/workflows/{workflow_id}/runs",
                {
                    "head_sha": sha,
                    "event": "pull_request",
                    "per_page": 100,
                    "page": page,
                },
            )
            page_runs = result.get("workflow_runs")
            if not isinstance(page_runs, list):
                raise GateError("workflow runs response is malformed")
            runs.extend(page_runs)
            if len(page_runs) < 100:
                break
        else:
            raise GateError("workflow run pagination limit exceeded")
        return runs

    def trusted_workflow_binding(
        self,
        workflow_file,
        workflow_name,
        base_sha,
        head_sha,
    ):
        encoded_path = urllib.parse.quote(workflow_file, safe="/")
        filename = urllib.parse.quote(workflow_file.rsplit("/", 1)[-1], safe="")
        workflow = self.get(f"/actions/workflows/{filename}")
        if (
            workflow.get("path") != workflow_file
            or not isinstance(workflow.get("id"), int)
        ):
            raise GateError(f"untrusted workflow identity: {workflow_file}")
        if workflow.get("name") != workflow_name:
            raise GateError(f"workflow name mismatch: {workflow_file}")
        base_blob = self.get(f"/contents/{encoded_path}", {"ref": base_sha})
        head_blob = self.get(f"/contents/{encoded_path}", {"ref": head_sha})
        if not base_blob.get("sha") or base_blob.get("sha") != head_blob.get("sha"):
            raise GateError(f"workflow changed in pull request: {workflow_file}")
        return workflow["id"]

    def workflow_jobs(self, run_id, attempt):
        jobs = []
        for page in range(1, _MAX_PAGES + 1):
            result = self.get(
                f"/actions/runs/{run_id}/attempts/{attempt}/jobs",
                {"per_page": 100, "page": page},
            )
            page_jobs = result.get("jobs")
            if not isinstance(page_jobs, list):
                raise GateError("workflow jobs response is malformed")
            jobs.extend(page_jobs)
            if len(page_jobs) < 100:
                break
        else:
            raise GateError("workflow job pagination limit exceeded")
        return jobs


def _runs_for_plan(client, plan):
    workflow_files = sorted(
        {job["workflow_file"] for job in plan["required_jobs"]}
    )
    bindings = {}
    base_sha = os.environ.get("BASE_SHA", "")
    try:
        expected_pr_number = int(os.environ.get("PULL_REQUEST_NUMBER", ""))
    except ValueError:
        expected_pr_number = -1
    if not _SHA_RE.fullmatch(base_sha):
        raise GateError("base commit SHA is invalid")
    if expected_pr_number < 1:
        raise GateError("pull request number is invalid")
    aliases = {
        workflow_file: sorted({
            job["workflow"] for job in plan["required_jobs"]
            if job["workflow_file"] == workflow_file
        })
        for workflow_file in workflow_files
    }
    for workflow_file in workflow_files:
        workflow_id = client.trusted_workflow_binding(
            workflow_file,
            aliases[workflow_file][0],
            base_sha,
            plan["expected_sha"],
        )
        for workflow_name in aliases[workflow_file]:
            bindings[(workflow_file, workflow_name)] = workflow_id
    plan["workflow_ids"] = {
        "\0".join(identity): workflow_id
        for identity, workflow_id in bindings.items()
    }

    evidence = []
    for workflow_file in workflow_files:
        workflow_id = bindings[(workflow_file, aliases[workflow_file][0])]
        for run in client.workflow_runs(workflow_id, plan["expected_sha"]):
            if run.get("path") != workflow_file:
                continue
            expected_workflow_id = bindings.get(
                (workflow_file, run.get("name"))
            )
            if (
                expected_workflow_id is None
                or run.get("workflow_id") != expected_workflow_id
            ):
                continue
            matching_pr = [
                pull_request
                for pull_request in run.get("pull_requests", ())
                if pull_request.get("number") == expected_pr_number
                and (pull_request.get("head") or {}).get("sha")
                == plan["expected_sha"]
                and (pull_request.get("base") or {}).get("sha")
                == base_sha
            ]
            if len(matching_pr) != 1:
                continue
            attempt = run.get("run_attempt")
            if not isinstance(attempt, int) or attempt < 1:
                raise GateError("workflow run attempt is invalid")
            jobs = client.workflow_jobs(run["id"], attempt)
            client.verify_run(run)
            evidence.append({
                "workflow_file": run.get("path"),
                "workflow": run.get("name"),
                "workflow_id": run.get("workflow_id"),
                "pull_number": expected_pr_number,
                "base_sha": matching_pr[0]["base"]["sha"],
                "head_sha": run.get("head_sha"),
                "run_head_sha": run.get("head_sha"),
                "pr_head_sha": matching_pr[0]["head"]["sha"],
                "event": run.get("event"),
                "run_id": run.get("id"),
                "attempt": run.get("run_attempt"),
                "status": run.get("status"),
                "conclusion": run.get("conclusion"),
                "jobs": [
                    {
                        "name": job.get("name"),
                        "head_sha": job.get("head_sha"),
                        "event": run.get("event"),
                        "run_id": job.get("run_id"),
                        "attempt": job.get("run_attempt"),
                        "status": job.get("status"),
                        "conclusion": job.get("conclusion"),
                        "workflow_file": run.get("path"),
                        "workflow": run.get("name"),
                        "workflow_id": run.get("workflow_id"),
                        "pull_number": expected_pr_number,
                        "base_sha": matching_pr[0]["base"]["sha"],
                        "run_head_sha": run.get("head_sha"),
                        "pr_head_sha": matching_pr[0]["head"]["sha"],
                    }
                    for job in jobs
                ],
            })
    return evidence


def _shadow_report():
    repository = os.environ.get("GITHUB_REPOSITORY", "")
    token = os.environ.get("GITHUB_TOKEN", "")
    event = os.environ.get("GITHUB_EVENT_NAME", "")
    if event == "workflow_dispatch":
        event = "pull_request"
    expected_sha = os.environ.get("EXPECTED_SHA", "")
    try:
        pull_number = int(os.environ.get("PULL_REQUEST_NUMBER", ""))
        expected_count = int(os.environ.get("CHANGED_FILES", ""))
    except ValueError:
        pull_number = -1
        expected_count = -1

    try:
        client = GitHub(repository, token)
    except GateError as error:
        plan = build_plan(_full_classification("api_unavailable"), expected_sha, event)
        report = aggregate(plan, [])
        report["errors"] = sorted(set(report["errors"] + [str(error)]))
        report["success"] = False
        report["plan"] = plan
        return report
    classification_errors = []
    try:
        if pull_number < 1 or expected_count < 0:
            raise GateError("pull request event metadata is invalid")
        base_sha = os.environ.get("BASE_SHA", "")
        client.verify_pull_request(
            pull_number, expected_sha, base_sha, expected_count
        )
        changes = client.pull_request_changes(pull_number, expected_count)
        client.verify_pull_request(
            pull_number, expected_sha, base_sha, expected_count
        )
        payload = {
            "diff_available": True,
            "release": False,
            "manual_full_qualification": False,
            "changes": changes,
        }
    except GateError as error:
        classification_errors.append(str(error))
        payload = {
            "diff_available": False,
            "release": False,
            "manual_full_qualification": False,
            "changes": [],
        }

    classification, classifier_status = classify(payload)
    plan = build_plan(
        classification,
        expected_sha,
        event,
        pull_number=pull_number,
        base_sha=os.environ.get("BASE_SHA", ""),
    )
    plan["classifier_status"] = classifier_status
    plan["classification_errors"] = classification_errors

    try:
        runs = _runs_for_plan(client, plan)
        client.verify_pull_request(
            pull_number, expected_sha,
            plan["base_sha"], expected_count
        )
        report = aggregate(plan, runs)
        if classification_errors:
            report["errors"] = sorted(set(
                report["errors"] + classification_errors
            ))
            report["success"] = False
    except GateError as error:
        report = aggregate(plan, [])
        report["errors"] = sorted(set(report["errors"] + [str(error)]))
        report["success"] = False

    report["plan"] = plan
    return report


def _write_summary(report):
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not summary_path:
        return
    outcome = "PASS" if report["success"] else "INCOMPLETE"
    required = sum(
        item["state"] != "not_required"
        for item in report["required_results"]
    )
    failed = sum(
        item["state"] not in ("success", "not_required")
        for item in report["required_results"]
    )
    categories = ", ".join(report["plan"]["classification"]["qualifications"])
    text = (
        f"## Shadow Qualification Gate: {outcome}\n\n"
        f"- Commit: `{report['expected_sha']}`\n"
        f"- Plan: {html.escape(categories)}\n"
        f"- Required identities: {required}\n"
        f"- Incomplete identities: {failed}\n"
        f"- Coverage gaps: {len(report['plan']['coverage_gaps'])}\n"
        f"- Aggregation errors: {len(report['errors'])}\n"
    )
    with open(summary_path, "a", encoding="utf-8") as summary:
        summary.write(text)


def main():
    if len(sys.argv) != 2 or sys.argv[1] != "shadow":
        print("usage: qualification_gate.py shadow", file=sys.stderr)
        return 2
    report = _shadow_report()
    print(json.dumps(report, sort_keys=True))
    _write_summary(report)
    return 0 if report["success"] else 1


if __name__ == "__main__":
    sys.exit(main())
