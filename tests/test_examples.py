"""Run both shipped command lines against their synthetic platform labels."""
import json
from pathlib import Path
import subprocess
import sys
import unittest

REPO = Path(__file__).resolve().parents[1]


class Examples(unittest.TestCase):
    def run_sample(self, directory, expected):
        proc = subprocess.run(
            [sys.executable, "-I", "witness.py", "check", "examples/plan.json",
             "--root", "examples/" + directory, "--json"],
            cwd=REPO, text=True, capture_output=True, timeout=15,
        )
        self.assertEqual(proc.returncode, expected, proc.stdout + proc.stderr)
        return json.loads(proc.stdout)["axes"]

    def test_six_valid_pairs(self):
        axes = self.run_sample("good", 0)
        self.assertEqual(len(axes), 6)
        self.assertTrue(all(axis["ok"] for axis in axes))
        self.assertEqual(sum(len(axis["required"]) for axis in axes), 8)

    def test_mixed_batch(self):
        axes = self.run_sample("gaps", 1)
        codes = {(axis["platform"], axis["version"]): {x["code"] for x in axis["issues"]}
                 for axis in axes}
        self.assertEqual(codes, {
            ("linux", "3.11"): set(),
            ("linux", "3.12"): {"MISSING_CASE"},
            ("macos", "3.11"): {"ALL_SKIPPED", "SKIPPED_CASE"},
            ("macos", "3.12"): {"MISSING_REPORT", "MISSING_CASE"},
            ("windows", "3.11"): {"SAME_CONTENT", "WRONG_ATTEMPT"},
            ("windows", "3.12"): {"SAME_CONTENT", "WRONG_ATTEMPT", "WRONG_VERSION"},
        })
