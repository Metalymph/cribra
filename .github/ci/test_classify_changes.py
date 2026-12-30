"""Focused tests for the CI change classifier."""

import importlib.util
import json
import subprocess
import sys
import unittest
from pathlib import Path


SCRIPT = Path(__file__).with_name("classify_changes.py")
SPEC = importlib.util.spec_from_file_location("classify_changes", SCRIPT)
CLASSIFIER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CLASSIFIER)


def request(*changes, release=False, manual=False, available=True):
    return {
        "diff_available": available,
        "release": release,
        "manual_full_qualification": manual,
        "changes": list(changes),
    }


def change(path, status="modified", previous_path=None):
    result = {"status": status, "path": path}
    if previous_path is not None:
        result["previous_path"] = previous_path
    return result


class ClassificationTests(unittest.TestCase):
    def plan(self, payload):
        return CLASSIFIER.classify(payload)[0]

    def test_website_lockfile_is_targeted_and_audited(self):
        plan = self.plan(request(change("website/package-lock.json")))
        self.assertEqual(
            plan["qualifications"],
            ["Website", "Security audits: npm"],
        )
        self.assertFalse(plan["full_qualification"])

    def test_website_docs_and_swift_docc_inputs_overlap(self):
        plan = self.plan(request(
            change("website/src/content/docs/guide.mdx"),
            change("bindings/swift/Documentation/Cribra.md"),
        ))
        self.assertIn("Website", plan["qualifications"])
        self.assertIn("Swift DocC", plan["qualifications"])
        self.assertIn("Swift bindings", plan["qualifications"])

    def test_shared_cargo_manifest_fails_closed_to_full(self):
        plan = self.plan(request(change("Cargo.toml")))
        self.assertTrue(plan["full_qualification"])
        self.assertEqual(plan["reasons"], ["shared_cargo"])

    def test_c_abi_source_runs_native_and_abi_qualification(self):
        plan = self.plan(request(change("crates/cribra-capi/src/lib.rs")))
        self.assertEqual(
            plan["qualifications"],
            ["Rust native", "Native C ABI", "MSRV"],
        )

    def test_react_native_and_consumer_dependency_changes(self):
        plan = self.plan(request(
            change("packages/cribra-react-native/src/index.ts"),
            change("packages/cribra-react-native/consumer/package-lock.json"),
            change("packages/cribra-react-native/tools/oracle/Cargo.lock"),
        ))
        self.assertEqual(
            plan["qualifications"],
            [
                "Rust native",
                "MSRV",
                "React Native",
                "Security audits: Rust",
                "Security audits: npm",
            ],
        )

    def test_multiple_dependency_ecosystems_overlap(self):
        plan = self.plan(request(
            change("website/package-lock.json"),
            change("bindings/python/requirements-build.txt"),
            change("packages/cribra-react-native/consumer/Gemfile.lock"),
        ))
        self.assertEqual(
            plan["qualifications"],
            [
                "Website",
                "React Native",
                "Security audits: npm",
                "Security audits: Ruby",
                "Security audits: Python",
            ],
        )

    def test_rename_classifies_both_old_and_new_paths(self):
        plan = self.plan(request(change(
            "packages/cribra/package.json",
            status="renamed",
            previous_path="website/package.json",
        )))
        self.assertEqual(
            plan["qualifications"],
            ["Website", "TypeScript", "Security audits: npm"],
        )
        self.assertEqual(
            plan["changes"][0]["previous_path"],
            "website/package.json",
        )

    def test_deleted_files_are_classified(self):
        plan = self.plan(request(change(
            "packages/cribra-guard/package-lock.json",
            status="deleted",
        )))
        self.assertEqual(
            plan["qualifications"],
            ["Cribra Guard", "Security audits: npm"],
        )

    def test_added_files_are_classified(self):
        plan = self.plan(request(change(
            "packages/cribra-guard/src/new-entry.ts",
            status="added",
        )))
        self.assertEqual(plan["qualifications"], ["Cribra Guard"])

    def test_unknown_path_triggers_full_qualification(self):
        plan = self.plan(request(change("new-area/unmapped.txt")))
        self.assertTrue(plan["full_qualification"])
        self.assertEqual(plan["reasons"], ["unknown_path"])

    def test_unknown_dependency_manifests_fail_closed(self):
        manifests = (
            ("crates/unmapped/Cargo.toml", "Security audits: Rust"),
            ("third-party/app/package-lock.json", "Security audits: npm"),
            ("vendor/unmapped/Gemfile.lock", "Security audits: Ruby"),
            ("tools/unmapped/requirements-dev.txt", "Security audits: Python"),
        )
        for path, audit_category in manifests:
            with self.subTest(path=path):
                plan = self.plan(request(change(path)))
                self.assertTrue(plan["full_qualification"])
                self.assertEqual(plan["reasons"], ["unknown_path"])
                self.assertNotIn(audit_category, plan["qualifications"])

    def test_unknown_dependency_manifest_renames_fail_closed(self):
        for old_path, new_path in (
            ("old/Cargo.toml", "crates/unmapped/Cargo.toml"),
            ("old/package.json", "third-party/app/package.json"),
            ("old/Gemfile", "vendor/unmapped/Gemfile"),
            ("old/pyproject.toml", "tools/unmapped/pyproject.toml"),
        ):
            with self.subTest(old_path=old_path, new_path=new_path):
                plan = self.plan(request(change(
                    new_path,
                    status="renamed",
                    previous_path=old_path,
                )))
                self.assertTrue(plan["full_qualification"])
                self.assertEqual(plan["reasons"], ["unknown_path"])

    def test_nested_manifest_under_standalone_directory_fails_closed(self):
        plan = self.plan(request(change("bindings/python/unmapped/Cargo.toml")))
        self.assertTrue(plan["full_qualification"])
        self.assertEqual(plan["reasons"], ["unknown_path"])

    def test_known_manifest_paths_keep_component_and_audit_categories(self):
        cases = (
            (
                "crates/cribra-mcp/Cargo.toml",
                ["Rust native", "MSRV", "MCP", "Security audits: Rust"],
            ),
            (
                "website/package-lock.json",
                ["Website", "Security audits: npm"],
            ),
            (
                "packages/cribra-react-native/consumer/Gemfile.lock",
                ["React Native", "Security audits: Ruby"],
            ),
            (
                "bindings/python/requirements-build.txt",
                ["Security audits: Python"],
            ),
            (
                "bindings/python/build-requirements.txt",
                ["Security audits: Python"],
            ),
            (
                "bindings/python/pyproject.toml",
                ["Security audits: Python"],
            ),
        )
        for path, expected in cases:
            with self.subTest(path=path):
                plan = self.plan(request(change(path)))
                self.assertFalse(plan["full_qualification"])
                self.assertEqual(plan["qualifications"], expected)

    def test_invalid_input_returns_full_plan_and_error_status(self):
        plan, status = CLASSIFIER.classify({"changes": "not-a-list"})
        self.assertTrue(plan["full_qualification"])
        self.assertEqual(status, 2)

    def test_ambiguous_path_returns_full_plan_and_error_status(self):
        plan, status = CLASSIFIER.classify(request(change("../Cargo.toml")))
        self.assertTrue(plan["full_qualification"])
        self.assertEqual(status, 2)

    def test_ambiguous_rename_triggers_full(self):
        plan, status = CLASSIFIER.classify(request(change(
            "website/index.astro",
            status="renamed",
        )))
        self.assertTrue(plan["full_qualification"])
        self.assertEqual(status, 2)

    def test_unavailable_diff_triggers_full(self):
        plan, status = CLASSIFIER.classify(request(
            change("website/index.astro"),
            available=False,
        ))
        self.assertTrue(plan["full_qualification"])
        self.assertEqual(plan["reasons"], ["diff_unavailable"])
        self.assertEqual(status, 2)

    def test_empty_change_list_is_ambiguous(self):
        plan, status = CLASSIFIER.classify(request())
        self.assertTrue(plan["full_qualification"])
        self.assertEqual(plan["reasons"], ["ambiguous_changes"])
        self.assertEqual(status, 2)

    def test_invalid_json_still_emits_full_plan(self):
        for invalid_json in ("{", '{"changes": [], "changes": []}'):
            with self.subTest(invalid_json=invalid_json):
                result = subprocess.run(
                    [sys.executable, str(SCRIPT)],
                    input=invalid_json,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(result.returncode, 2)
                plan = json.loads(result.stdout)
                self.assertTrue(plan["full_qualification"])
                self.assertEqual(plan["reasons"], ["invalid_json"])

    def test_ci_infrastructure_is_full_qualification(self):
        plan = self.plan(request(change(".github/workflows/ci.yml")))
        self.assertTrue(plan["full_qualification"])

    def test_release_and_manual_request_are_full(self):
        for payload in (
            request(release=True, available=False),
            request(manual=True, available=False),
        ):
            with self.subTest(payload=payload):
                plan = self.plan(payload)
                self.assertTrue(plan["full_qualification"])
                self.assertEqual(plan["qualifications"], ["Full qualification"])

    def test_change_order_does_not_change_plan(self):
        first = self.plan(request(
            change("website/package-lock.json"),
            change("packages/cribra/package.json"),
        ))
        second = self.plan(request(
            change("packages/cribra/package.json"),
            change("website/package-lock.json"),
        ))
        self.assertEqual(first, second)


if __name__ == "__main__":
    unittest.main()
