"""Regression tests for the shadow qualification plan and result contract."""

import unittest

import qualification_gate as gate
from classify_changes import classify


SHA = "a" * 40
OTHER_SHA = "b" * 40


def classification(*categories, full=False):
    return {
        "schema_version": 1,
        "full_qualification": full,
        "qualifications": ["Full qualification"] if full else list(categories),
        "reasons": [],
        "errors": [],
        "changes": [],
    }


def make_plan(value, expected_sha=SHA, event="pull_request"):
    initial = gate.build_plan(value, expected_sha, event)
    identities = {
        (job["workflow_file"], job["workflow"])
        for job in initial["required_jobs"]
    }
    workflow_ids = {
        identity: index
        for index, identity in enumerate(sorted(identities), start=1000)
    }
    return gate.build_plan(
        value,
        expected_sha,
        event,
        expected_workflow_ids=workflow_ids,
        pull_number=123,
        base_sha=OTHER_SHA,
    )


def successful_evidence(plan):
    grouped = {}
    for job in plan["required_jobs"]:
        key = (job["workflow_file"], job["workflow"])
        grouped.setdefault(key, []).append(job)

    runs = []
    for run_id, ((workflow_file, workflow), jobs) in enumerate(
        sorted(grouped.items()), start=100
    ):
        run = {
            "workflow_file": workflow_file,
            "workflow": workflow,
            "workflow_id": plan["workflow_ids"]["\0".join((workflow_file, workflow))],
            "pull_number": plan["pull_number"],
            "base_sha": plan["base_sha"],
            "head_sha": plan["expected_sha"],
            "pr_head_sha": plan["expected_sha"],
            "event": plan["event"],
            "run_id": run_id,
            "attempt": 1,
            "status": "completed",
            "conclusion": "success",
            "jobs": [],
        }
        for expected in jobs:
            run["jobs"].append({
                "name": expected["job"],
                "workflow_file": workflow_file,
                "workflow": workflow,
                "workflow_id": run["workflow_id"],
                "pull_number": plan["pull_number"],
                "base_sha": plan["base_sha"],
                "head_sha": plan["expected_sha"],
                "pr_head_sha": plan["expected_sha"],
                "event": plan["event"],
                "run_id": run_id,
                "attempt": 1,
                "status": "completed",
                "conclusion": "success",
            })
        runs.append(run)
    return runs


def _find_job(runs, job_name):
    return next(
        job
        for run in runs
        for job in run["jobs"]
        if job["name"] == job_name
    )


class QualificationPlanTests(unittest.TestCase):
    def test_ruleset_required_context_catalog_is_preserved(self):
        self.assertEqual(len(gate.REQUIRED_CONTEXT_JOBS), 14)

    def test_mcp_packaged_catalog_has_only_the_four_active_targets(self):
        packaged = {
            job["job"]
            for job in gate.QUALIFICATION_JOBS["MCP"]
            if job["job"].startswith("Packaged ")
        }
        self.assertEqual(
            packaged,
            {
                "Packaged x86_64-unknown-linux-gnu",
                "Packaged aarch64-unknown-linux-gnu",
                "Packaged aarch64-apple-darwin",
                "Packaged x86_64-pc-windows-msvc",
            },
        )
        self.assertNotIn("Packaged x86_64-apple-darwin", packaged)

    def test_category_mapping_is_explicit_and_deterministic(self):
        first = make_plan(
            classification("Security audits: npm", "Native C ABI"), SHA
        )
        second = make_plan(
            classification("Native C ABI", "Security audits: npm"), SHA
        )
        self.assertEqual(first, second)
        self.assertEqual(
            [job["job"] for job in first["required_jobs"]],
            [
                "Native C ABI (macos-latest)",
                "Native C ABI (ubuntu-latest)",
                "Native C ABI (windows-latest)",
                "npm dependency audit",
            ],
        )

    def test_full_qualification_includes_every_required_identity(self):
        plan = make_plan(classification(full=True), SHA)
        self.assertTrue(plan["full_qualification"])
        self.assertGreater(len(plan["required_jobs"]), 15)
        self.assertEqual(len(plan["coverage_gaps"]), 1)
        self.assertEqual(
            sum(job["job"] == "Rust 1.97" for job in plan["required_jobs"]),
            2,
        )

    def test_unknown_classification_falls_back_to_full(self):
        plan = make_plan(classification("Unrecognized category"), SHA)
        self.assertTrue(plan["full_qualification"])
        self.assertGreater(len(plan["required_jobs"]), 15)
        self.assertTrue(plan["plan_errors"])

    def test_non_pull_request_event_falls_back_to_full(self):
        plan = make_plan(classification("Website"), SHA, event="schedule")
        self.assertTrue(plan["full_qualification"])
        self.assertEqual(plan["classification"]["reasons"], ["unsupported_event"])

    def test_classifier_unknown_path_selects_full(self):
        result, status = classify({
            "diff_available": True,
            "release": False,
            "manual_full_qualification": False,
            "changes": [{"status": "modified", "path": "unmapped/file"}],
        })
        plan = make_plan(result, SHA)
        self.assertEqual(status, 0)
        self.assertTrue(plan["full_qualification"])

    def test_incomplete_classification_is_full(self):
        result, status = classify({
            "diff_available": False,
            "release": False,
            "manual_full_qualification": False,
            "changes": [],
        })
        plan = make_plan(result, SHA)
        self.assertEqual(status, 2)
        self.assertTrue(plan["full_qualification"])

    def test_invalid_sha_fails_closed(self):
        plan = make_plan(classification("Website"), "not-a-sha")
        self.assertTrue(plan["full_qualification"])
        self.assertTrue(plan["plan_errors"])

    def test_react_native_reports_missing_existing_workflow_mapping(self):
        plan = gate.build_plan(classification("React Native"), SHA)
        self.assertFalse(plan["required_jobs"])
        self.assertEqual(len(plan["coverage_gaps"]), 1)
        self.assertTrue(any(
            command.startswith("npm run test:host")
            for command in plan["coverage_gaps"][0]["commands"]
        ))


class ResultAggregationTests(unittest.TestCase):
    def setUp(self):
        self.plan = make_plan(
            classification("Native C ABI", "Security audits: npm"), SHA
        )
        self.runs = successful_evidence(self.plan)

    def test_complete_successful_qualification(self):
        report = gate.aggregate(self.plan, self.runs)
        self.assertTrue(report["success"])
        self.assertTrue(
            all(item["state"] == "success" for item in report["required_results"])
        )

    def test_missing_required_result_fails(self):
        self.runs[0]["jobs"].pop()
        report = gate.aggregate(self.plan, self.runs)
        self.assertFalse(report["success"])
        self.assertTrue(any("missing job result" in error for error in report["errors"]))

    def test_failed_required_job_fails(self):
        _find_job(self.runs, "Native C ABI (ubuntu-latest)")["conclusion"] = "failure"
        report = gate.aggregate(self.plan, self.runs)
        self.assertFalse(report["success"])
        self.assertTrue(any("(failure)" in error for error in report["errors"]))

    def test_cancelled_required_job_fails(self):
        _find_job(self.runs, "Native C ABI (macos-latest)")["conclusion"] = "cancelled"
        report = gate.aggregate(self.plan, self.runs)
        self.assertFalse(report["success"])
        self.assertTrue(any("(cancelled)" in error for error in report["errors"]))

    def test_unexpectedly_skipped_required_job_fails(self):
        _find_job(self.runs, "Native C ABI (windows-latest)")["conclusion"] = "skipped"
        report = gate.aggregate(self.plan, self.runs)
        self.assertFalse(report["success"])
        self.assertTrue(any("(skipped)" in error for error in report["errors"]))

    def test_legitimately_unnecessary_job_is_not_required(self):
        job = gate.QUALIFICATION_JOBS["WASM"][0]
        run = {
            "workflow_file": job["workflow_file"],
            "workflow": job["workflow"],
            "head_sha": SHA,
            "event": "pull_request",
            "run_id": 800,
            "attempt": 1,
            "status": "completed",
            "conclusion": "success",
            "jobs": [{
                "name": job["job"],
                "workflow_file": job["workflow_file"],
                "workflow": job["workflow"],
                "head_sha": SHA,
                "event": "pull_request",
                "run_id": 800,
                "attempt": 1,
                "status": "completed",
                "conclusion": "skipped",
            }],
        }
        report = gate.aggregate(self.plan, [*self.runs, run])
        self.assertTrue(report["success"])
        self.assertIn(
            "not_required",
            [item["state"] for item in report["required_results"]],
        )

    def test_wrong_commit_sha_is_rejected(self):
        self.runs[0]["head_sha"] = OTHER_SHA
        for job in self.runs[0]["jobs"]:
            job["head_sha"] = OTHER_SHA
        report = gate.aggregate(self.plan, self.runs)
        self.assertFalse(report["success"])
        self.assertTrue(any("identity mismatch" in error for error in report["errors"]))

    def test_stale_job_attempt_is_rejected(self):
        run = self.runs[0]
        run["attempt"] = 2
        run["jobs"][0]["attempt"] = 1
        report = gate.aggregate(self.plan, self.runs)
        self.assertFalse(report["success"])
        self.assertTrue(any("stale or mismatched" in error for error in report["errors"]))

    def test_duplicate_job_identity_is_ambiguous(self):
        run = self.runs[0]
        run["jobs"].append(dict(run["jobs"][0]))
        report = gate.aggregate(self.plan, self.runs)
        self.assertFalse(report["success"])
        self.assertTrue(any("ambiguous job result" in error for error in report["errors"]))

    def test_duplicate_workflow_runs_are_ambiguous(self):
        duplicate = dict(self.runs[0])
        duplicate["run_id"] = 999
        for job in duplicate["jobs"]:
            job["run_id"] = 999
        report = gate.aggregate(self.plan, [*self.runs, duplicate])
        self.assertFalse(report["success"])
        self.assertTrue(any("ambiguous workflow run" in error for error in report["errors"]))

    def test_stale_attempt_record_is_not_used_when_newer_attempt_exists(self):
        run = self.runs[0]
        stale = dict(run)
        stale["attempt"] = 1
        current = dict(run)
        current["attempt"] = 2
        current["jobs"] = [dict(job, attempt=2) for job in run["jobs"]]
        stale["jobs"] = [dict(job, attempt=1) for job in run["jobs"]]
        report = gate.aggregate(self.plan, [stale, current, *self.runs[1:]])
        self.assertTrue(report["success"])

    def test_stale_workflow_definition_is_not_trusted(self):
        class FakeGitHub:
            responses = {
                "/actions/workflows/ci.yml": {
                    "id": 123,
                    "path": ".github/workflows/ci.yml",
                    "name": "CI",
                },
                "/contents/.github/workflows/ci.yml": {"sha": "trusted-base"},
            }

            def get(self, path, query=None):
                if query == {"ref": SHA}:
                    return {"sha": "changed-by-pr"}
                return self.responses[path]

        with self.assertRaises(gate.GateError):
            gate.GitHub.trusted_workflow_binding(
                FakeGitHub(),
                ".github/workflows/ci.yml",
                "CI",
                OTHER_SHA,
                SHA,
            )


    def test_incomplete_workflow_cannot_qualify(self):
        for status in ("queued", "in_progress"):
            with self.subTest(status=status):
                self.runs[0]["status"] = status
                self.runs[0]["conclusion"] = None
                report = gate.aggregate(self.plan, self.runs)
                self.assertFalse(report["success"])
                self.assertTrue(any(
                    "workflow run is incomplete" in error
                    for error in report["errors"]
                ))

    def test_wrong_job_sha_is_rejected(self):
        self.runs[0]["jobs"][0]["head_sha"] = OTHER_SHA
        report = gate.aggregate(self.plan, self.runs)
        self.assertFalse(report["success"])

    def test_wrong_job_run_id_is_rejected(self):
        self.runs[0]["jobs"][0]["run_id"] = 99999
        report = gate.aggregate(self.plan, self.runs)
        self.assertFalse(report["success"])

    def test_wrong_base_sha_is_rejected(self):
        self.runs[0]["base_sha"] = SHA
        report = gate.aggregate(self.plan, self.runs)
        self.assertFalse(report["success"])

    def test_coverage_gap_fails_instead_of_success_fallback(self):
        plan = make_plan(classification("React Native"), SHA)
        report = gate.aggregate(plan, [])
        self.assertFalse(report["success"])
        self.assertTrue(any("no workflow identity" in error for error in report["errors"]))

    def test_run_attempt_is_required(self):
        self.runs[0]["attempt"] = None
        report = gate.aggregate(self.plan, self.runs)
        self.assertFalse(report["success"])
        self.assertTrue(any("ambiguous workflow attempt" in error for error in report["errors"]))



class RestAdapterTests(unittest.TestCase):
    def test_rest_evidence_contract(self):
        from unittest.mock import patch

        class FakeGitHub(gate.GitHub):
            def __init__(self, mutation):
                self.mutation = mutation

            def get(self, path, query=None):
                if path == "/actions/workflows/ci.yml":
                    return {
                        "id": 316184419,
                        "path": ".github/workflows/ci.yml",
                        "name": "CI",
                    }

                if path == "/contents/.github/workflows/ci.yml":
                    return {"sha": "trusted-workflow-blob"}

                if path == "/actions/workflows/316184419/runs":
                    return {"workflow_runs": [{
                        "id": 52643387704,
                        "workflow_id": 316184419,
                        "name": "CI",
                        "path": ".github/workflows/ci.yml",
                        "event": "pull_request",
                        "head_sha": SHA,
                        "run_attempt": 2,
                        "status": "completed",
                        "conclusion": "success",
                        "pull_requests": [{
                            "number": 123,
                            "head": {"sha": SHA},
                            "base": {"sha": OTHER_SHA},
                        }],
                    }]}

                if path == "/actions/runs/52643387704":
                    return {
                        "id": 52643387704,
                        "workflow_id": 316184419,
                        "head_sha": SHA,
                        "run_attempt": 2,
                        "status": "completed",
                        "conclusion": "success",
                    }

                if path == "/actions/runs/52643387704/attempts/2/jobs":
                    jobs = [{
                        "name": job["job"],
                        "run_id": 52643387704,
                        "run_attempt": 2,
                        "head_sha": SHA,
                        "status": "completed",
                        "conclusion": "success",
                    } for job in gate.QUALIFICATION_JOBS["Native C ABI"]]

                    jobs[0].update(self.mutation)
                    return {"jobs": jobs}

                raise AssertionError(f"Unexpected REST endpoint: {path}")

        cases = [
            ({}, True),
            ({"head_sha": OTHER_SHA}, False),
            ({"run_attempt": 1}, False),
            ({"run_id": 999}, False),
            ({"status": "queued", "conclusion": None}, False),
            ({"conclusion": "failure"}, False),
        ]

        for mutation, expected in cases:
            with self.subTest(mutation=mutation):
                plan = make_plan(classification("Native C ABI"))

                with patch.dict(gate.os.environ, {
                    "BASE_SHA": OTHER_SHA,
                    "PULL_REQUEST_NUMBER": "123",
                }):
                    runs = gate._runs_for_plan(
                        FakeGitHub(mutation), plan
                    )

                report = gate.aggregate(plan, runs)
                self.assertEqual(
                    report["success"], expected, report
                )



class SnapshotConsistencyTests(unittest.TestCase):
    def test_changed_pull_request_snapshot_is_rejected(self):
        class FakeGitHub(gate.GitHub):
            def __init__(self):
                pass

            def get(self, path, query=None):
                return {
                    "number": 123,
                    "state": "open",
                    "head": {"sha": OTHER_SHA},
                    "base": {"sha": OTHER_SHA},
                    "changed_files": 2,
                }

        with self.assertRaises(gate.GateError):
            FakeGitHub().verify_pull_request(
                123, SHA, OTHER_SHA, 2
            )

    def test_changed_run_attempt_is_rejected(self):
        class FakeGitHub(gate.GitHub):
            def __init__(self):
                pass

            def get(self, path, query=None):
                return {
                    "id": 100,
                    "workflow_id": 200,
                    "head_sha": SHA,
                    "run_attempt": 3,
                    "status": "completed",
                    "conclusion": "success",
                }

        with self.assertRaises(gate.GateError):
            FakeGitHub().verify_run({
                "id": 100,
                "workflow_id": 200,
                "head_sha": SHA,
                "run_attempt": 2,
                "status": "completed",
                "conclusion": "success",
            })


if __name__ == "__main__":
    unittest.main()
