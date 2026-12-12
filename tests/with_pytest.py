"""Optional producer acceptance tests. Run with Python where pytest is installed."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "witness.py"
VERSION = f"{sys.version_info.major}.{sys.version_info.minor}"
SOURCE = """\
import sys
import pytest

@pytest.fixture(scope="session", autouse=True)
def origin(record_testsuite_property):
    record_testsuite_property("matrix.platform", sys.platform)
    record_testsuite_property("matrix.version", f"{sys.version_info.major}.{sys.version_info.minor}")
    record_testsuite_property("matrix.run", "local")
    record_testsuite_property("matrix.attempt", 2)
"""


class Producer(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.plan = {"run": "local", "attempt": 2, "required": [["test_sample", "test_login"]],
                     "axes": [{"platform": sys.platform, "version": VERSION,
                               "reports": ["result.xml"]}]}

    def cli(self, expected, *args):
        env = {"PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"}
        if "SYSTEMROOT" in os.environ:
            env["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
        result = subprocess.run([sys.executable, "-I", "-B", *args], cwd=self.base,
                                env=env, text=True, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, expected, result.stderr + result.stdout)
        return result.stdout

    def produce(self, source, expected=0):
        (self.base / "test_sample.py").write_text(source, encoding="utf-8")
        (self.base / "pytest.ini").write_text("[pytest]\njunit_family = xunit2\n", encoding="utf-8")
        self.cli(expected, "-m", "pytest", "-p", "no:cacheprovider", "-q", "-c", "pytest.ini",
                 "--junitxml=result.xml", "test_sample.py")

    def check(self, expected):
        (self.base / "plan.json").write_text(json.dumps(self.plan), encoding="utf-8")
        text = self.cli(expected, SCRIPT, "check", "plan.json", "--json")
        return json.loads(text)["axes"][0]

    def test_embedded_properties_and_stale_attempt(self):
        self.produce(SOURCE + "\ndef test_login():\n    assert 2 + 2 == 4\n")
        self.assertEqual(self.check(0)["reports"][0]["binding"], "xml")
        self.plan["attempt"] = 3
        self.assertIn({"code": "WRONG_ATTEMPT", "report": "result.xml"}, self.check(1)["issues"])

    def test_all_skipped_despite_successful_pytest_exit(self):
        self.produce(SOURCE + "\ndef test_login():\n    pytest.skip('synthetic')\n")
        codes = {item["code"] for item in self.check(1)["issues"]}
        self.assertEqual(codes, {"ALL_SKIPPED", "SKIPPED_CASE"})

    def test_plain_xml_and_producer_receipt(self):
        self.produce("def test_login():\n    assert 2 + 2 == 4\n")
        self.assertIn({"code": "UNBOUND", "report": "result.xml"}, self.check(1)["issues"])
        self.cli(0, SCRIPT, "record", "result.xml", "--platform", sys.platform,
                 "--version", VERSION, "--run", "local", "--attempt", "2")
        self.assertEqual(self.check(0)["reports"][0]["binding"], "receipt")

    def test_assertion_failure_is_observed(self):
        self.produce(SOURCE + "\ndef test_login():\n    assert 2 + 2 == 5\n", expected=1)
        row = self.check(1)
        self.assertEqual(row["required"][0]["observations"][0]["outcome"], "failed")


if __name__ == "__main__":
    unittest.main(verbosity=2)
