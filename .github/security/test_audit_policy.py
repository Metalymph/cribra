"""Regression tests for dependency audit exception policies."""

import copy
import datetime
import importlib.util
import unittest
import tempfile
import subprocess
import json
from pathlib import Path
from unittest.mock import patch


HERE = Path(__file__).resolve().parent


def load_module(name, filename):
    spec = importlib.util.spec_from_file_location(
        name, HERE / filename
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


npm = load_module("npm_audit", "npm-audit.py")
ruby = load_module("ruby_audit", "ruby-audit.py")

BASELINE_DATE = datetime.date(2026, 12, 13)

NPM_MANIFEST = (
    "packages/cribra-react-native/consumer/package-lock.json"
)

RUBY_MANIFEST = (
    "packages/cribra-react-native/consumer/Gemfile.lock"
)


class PolicyFixtureTests(unittest.TestCase):
    """Provide isolated policy inputs without mocking enforcement."""

    def configure_policy(self, module, entries):
        directory = tempfile.TemporaryDirectory(
            prefix="cribra-audit-test-"
        )
        self.addCleanup(directory.cleanup)

        self.root = Path(directory.name)
        self.policy_path = self.root / "exceptions.json"
        self.policy_path.write_text(json.dumps(entries))

        for name, value in (
            ("ROOT", self.root),
            ("POLICY", self.policy_path),
            ("TODAY", BASELINE_DATE),
        ):
            patcher = patch.object(module, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

        return module.load_policy()


class NpmPolicyTests(PolicyFixtureTests):

    def setUp(self):
        self.policy = self.configure_policy(npm, [{
            "manifest": NPM_MANIFEST,
            "package": "glob",
            "advisory": "GHSA-c6wh-w8c3-cv3g",
            "severity": "moderate",
            "installed": {
                "node_modules/glob": "7.2.3",
            },
            "reason": "Synthetic regression test fixture.",
            "expires": "2027-01-12",
        }])

        lock = {
            "lockfileVersion": 3,
            "packages": {
                "node_modules/glob": {
                    "version": "7.2.3",
                },
            },
        }

        for manifest in (
            NPM_MANIFEST,
            "website/package-lock.json",
        ):
            path = self.root / manifest
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(lock))

        self.report = {
            "glob": {
                "name": "glob",
                "nodes": ["node_modules/glob"],
                "via": [{
                    "name": "glob",
                    "dependency": "glob",
                    "severity": "moderate",
                    "url": (
                        "https://github.com/advisories/"
                        "GHSA-c6wh-w8c3-cv3g"
                    ),
                }],
            }
        }

    def inspect(self):
        return npm.inspect(
            NPM_MANIFEST, self.report, self.policy, set()
        )

    def test_known_advisory(self):
        self.assertEqual(self.inspect(), [])

    def test_unknown_advisory(self):
        self.report["glob"]["via"][0]["url"] = (
            "https://github.com/advisories/GHSA-xxxx-yyyy-zzzz"
        )
        self.assertTrue(self.inspect())

    def test_unknown_additional_advisory(self):
        entry = copy.deepcopy(self.report["glob"]["via"][0])
        entry["url"] = (
            "https://github.com/advisories/GHSA-xxxx-yyyy-zzzz"
        )
        self.report["glob"]["via"].append(entry)
        self.assertTrue(self.inspect())

    def test_severity_escalation(self):
        self.report["glob"]["via"][0]["severity"] = "high"

        with self.assertRaises(ValueError):
            self.inspect()

    def test_version_scope_change(self):
        for exception in self.policy.values():
            if exception["package"] == "glob":
                exception["installed"]["node_modules/glob"] = "0.0.0"

        with self.assertRaises(ValueError):
            self.inspect()

    def test_wrong_manifest(self):
        self.assertTrue(npm.inspect(
            "website/package-lock.json",
            self.report,
            self.policy,
            set(),
        ))

    def test_propagated_vulnerability(self):
        self.report["parent"] = {
            "name": "parent",
            "via": ["glob"],
        }
        self.assertEqual(self.inspect(), [])

    def test_unexplained_cycle(self):
        self.report["a"] = {
            "name": "a",
            "via": ["b"],
        }
        self.report["b"] = {
            "name": "b",
            "via": ["a"],
        }
        self.assertTrue(self.inspect())

    def test_unresolved_edge(self):
        self.report["parent"] = {
            "name": "parent",
            "via": ["missing"],
        }

        with self.assertRaises(ValueError):
            self.inspect()

    def test_expired_policy(self):
        with patch.object(
            npm, "TODAY", datetime.date(2027, 1, 13)
        ):
            with self.assertRaises(ValueError):
                npm.load_policy()


    def test_empty_policy_clean_report(self):
        self.policy_path.write_text("[]")
        policy = npm.load_policy()
        self.assertEqual(policy, {})

        used = set()
        self.assertEqual(
            npm.inspect(NPM_MANIFEST, {}, policy, used),
            [],
        )
        self.assertEqual(used, set())

    def test_empty_policy_unapproved_advisory(self):
        self.policy_path.write_text("[]")
        policy = npm.load_policy()

        used = set()
        failures = npm.inspect(
            NPM_MANIFEST, self.report, policy, used
        )

        self.assertEqual(len(failures), 1)
        self.assertIn("Unapproved advisory", failures[0])
        self.assertEqual(used, set())


class RubyPolicyTests(PolicyFixtureTests):

    def setUp(self):
        self.policy = self.configure_policy(ruby, [{
            "manifest": RUBY_MANIFEST,
            "package": "activesupport",
            "version": "7.2.4",
            "advisory": "GHSA-8474-xrp6-wh69",
            "severity": "high",
            "reason": "Synthetic regression test fixture.",
            "expires": "2027-01-12",
        }])

        self.findings = [{
            "type": "unpatched_gem",
            "gem": {
                "name": "activesupport",
                "version": "7.2.4",
            },
            "advisory": {
                "id": "GHSA-8474-xrp6-wh69",
                "criticality": "high",
            },
        }]

    def inspect(self):
        return ruby.inspect(
            RUBY_MANIFEST, self.findings, self.policy, set()
        )

    def test_known_advisory(self):
        self.inspect()

    def test_unknown_advisory(self):
        self.findings[0]["advisory"]["id"] = "GHSA-xxxx-yyyy-zzzz"

        with self.assertRaises(ValueError):
            self.inspect()

    def test_version_change(self):
        self.findings[0]["gem"]["version"] = "7.2.5"

        with self.assertRaises(ValueError):
            self.inspect()

    def test_severity_escalation(self):
        self.findings[0]["advisory"]["criticality"] = "critical"

        with self.assertRaises(ValueError):
            self.inspect()

    def test_wrong_manifest(self):
        with self.assertRaises(ValueError):
            ruby.inspect(
                "other/Gemfile.lock",
                self.findings,
                self.policy,
                set(),
            )

    def test_unknown_finding_type(self):
        self.findings[0]["type"] = "unexpected"

        with self.assertRaises(ValueError):
            self.inspect()

    def test_expired_policy(self):
        with patch.object(
            ruby, "TODAY", datetime.date(2027, 1, 13)
        ):
            with self.assertRaises(ValueError):
                ruby.load_policy()



    def test_empty_policy_clean_report(self):
        self.policy_path.write_text("[]")
        policy = ruby.load_policy()
        self.assertEqual(policy, {})

        used = set()
        ruby.inspect(RUBY_MANIFEST, [], policy, used)
        self.assertEqual(used, set())

    def test_empty_policy_unapproved_advisory(self):
        self.policy_path.write_text("[]")
        policy = ruby.load_policy()

        used = set()
        with self.assertRaisesRegex(
            ValueError, "Unapproved advisory"
        ):
            ruby.inspect(
                RUBY_MANIFEST, self.findings, policy, used
            )
        self.assertEqual(used, set())


class AuditFailureTests(unittest.TestCase):

    def check_rejected(self, module, manifest, code, output):
        result = subprocess.CompletedProcess(
            args=["audit"],
            returncode=code,
            stdout=output,
            stderr="",
        )

        with patch.object(
            module.subprocess, "run", return_value=result
        ):
            with self.assertRaises((ValueError, KeyError)):
                module.audit(manifest)

    def test_npm_network_failure(self):
        self.check_rejected(npm, NPM_MANIFEST, 2, "")

    def test_npm_invalid_json(self):
        self.check_rejected(npm, NPM_MANIFEST, 0, "invalid")

    def test_npm_error_response(self):
        self.check_rejected(
            npm, NPM_MANIFEST, 1,
            json.dumps({"error": "registry unavailable"}),
        )

    def test_npm_unknown_schema(self):
        self.check_rejected(
            npm, NPM_MANIFEST, 0,
            json.dumps({"auditReportVersion": 99}),
        )

    def test_npm_inconsistent_exit(self):
        self.check_rejected(
            npm, NPM_MANIFEST, 1,
            json.dumps({
                "auditReportVersion": 2,
                "vulnerabilities": {},
                "metadata": {
                    "vulnerabilities": {"total": 0}
                },
            }),
        )

    def test_ruby_network_failure(self):
        self.check_rejected(ruby, RUBY_MANIFEST, 2, "")

    def test_ruby_invalid_json(self):
        self.check_rejected(ruby, RUBY_MANIFEST, 0, "invalid")

    def test_ruby_unknown_schema(self):
        self.check_rejected(
            ruby, RUBY_MANIFEST, 0,
            json.dumps({"version": "99.0.0", "results": []}),
        )

    def test_ruby_inconsistent_exit(self):
        self.check_rejected(
            ruby, RUBY_MANIFEST, 1,
            json.dumps({"version": "0.9.3", "results": []}),
        )

    def test_audit_timeout(self):
        for module, manifest in (
            (npm, NPM_MANIFEST),
            (ruby, RUBY_MANIFEST),
        ):
            with self.subTest(manifest=manifest):
                with patch.object(
                    module.subprocess,
                    "run",
                    side_effect=subprocess.TimeoutExpired("audit", 1),
                ):
                    with self.assertRaises(subprocess.TimeoutExpired):
                        module.audit(manifest)


if __name__ == "__main__":
    unittest.main(verbosity=2)
