"""Exercise the public CLI from an unrelated working directory."""
import hashlib
import json
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import unittest

try:
    import resource
except ImportError:  # Windows
    resource = None

SCRIPT = Path(__file__).resolve().parents[1] / "witness.py"
LOGIN = '<testcase classname="auth" name="login"/>'
OTHER = '<testcase classname="auth" name="logout"/>'
SKIP = '<testcase classname="auth" name="login"><skipped/></testcase>'


def suite(cases=LOGIN, platform="linux", version="3.12", run="r7", attempt="2"):
    return (
        '<testsuite><properties>'
        f'<property name="matrix.platform" value="{platform}"/>'
        f'<property name="matrix.version" value="{version}"/>'
        f'<property name="matrix.run" value="{run}"/>'
        f'<property name="matrix.attempt" value="{attempt}"/>'
        f'</properties>{cases}</testsuite>'
    )


class Witness(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.data = self.base / "matrix"
        self.data.mkdir()
        self.plan = {
            "run": "r7", "attempt": 2, "required": [["auth", "login"]],
            "axes": [{"platform": "linux", "version": "3.12", "reports": ["a.xml"]}],
        }

    def put(self, name, xml):
        path = self.data / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(xml, encoding="utf-8")
        return path

    def cli(self, *args, **kwargs):
        return subprocess.run(
            [sys.executable, "-I", str(SCRIPT), *args], cwd=self.base, text=True,
            capture_output=True, encoding="utf-8", timeout=12, **kwargs,
        )

    def redirected(self, *args):
        # -I ignores PYTHONIOENCODING. Set a strict legacy code page on the
        # pipe itself so this also exercises the CLI on UTF-8 hosts.
        boot = ("import runpy, sys; sys.argv.pop(0); "
                "sys.stdout.reconfigure(encoding='cp1252', errors='strict'); "
                "runpy.run_path(sys.argv[0], run_name='__main__')")
        return subprocess.run([sys.executable, "-I", "-c", boot, str(SCRIPT), *args],
                              cwd=self.base, capture_output=True, encoding="cp1252", timeout=12)

    def test_redirected_record_reports_success_after_writing_unicode_path(self):
        path = self.put("café 登录.xml", f"<testsuite>{LOGIN}</testsuite>")
        args = ("record", str(path), "--run", "r7", "--attempt", "2",
                "--platform", "linux", "--version", "3.12")
        result = self.redirected(*args)
        receipt = Path(str(path) + ".witness.json")
        before = receipt.read_bytes()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(r"café \u767b\u5f55.xml.witness.json", result.stdout)
        self.assertEqual(self.redirected(*args).returncode, 2)
        self.assertEqual(receipt.read_bytes(), before)

    def test_redirected_check_preserves_verdict_and_case_name(self):
        self.plan["required"][0][1] = "café 登录"
        self.put("a.xml", suite(LOGIN.replace("login", "café 登录")))
        self.put("plan.json", json.dumps(self.plan))
        result = self.redirected("check", "matrix/plan.json")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(r"café \u767b\u5f55", result.stdout)
        self.assertEqual(self.check(0)[0]["required"][0]["name"], "café 登录")

    def check(self, expected=1, *args):
        self.put("plan.json", json.dumps(self.plan))
        result = self.cli("check", "matrix/plan.json", "--json", *args)
        self.assertEqual(result.returncode, expected, result.stderr + result.stdout)
        self.assertEqual(result.stderr, "")
        doc = json.loads(result.stdout)
        self.assertEqual(doc["ok"], expected == 0)
        return doc["axes"]

    def codes(self, row):
        return {problem["code"] for problem in row["issues"]}

    def second_axis(self, report="b.xml"):
        self.plan["axes"].append(
            {"platform": "windows", "version": "3.12", "reports": [report]}
        )

    def test_same_case_on_two_platforms_and_extra_requirement_on_one(self):
        self.second_axis("win/b.xml")
        self.plan["axes"][1]["required"] = [["auth", "logout"]]
        self.put("a.xml", suite())
        self.put("win/b.xml", suite(OTHER + LOGIN, platform="windows"))
        linux, windows = self.check(0)
        self.assertTrue(linux["ok"] and windows["ok"])
        self.assertEqual([c["name"] for c in linux["required"]], ["login"])
        self.assertEqual([c["name"] for c in windows["required"]], ["login", "logout"])
        self.assertEqual(windows["required"][1]["observations"],
                         [{"report": "win/b.xml", "outcome": "passed"}])
        self.assertEqual(linux["reports"][0]["sha256"],
                         hashlib.sha256(suite().encode()).hexdigest())

    def test_matching_counts_and_another_platform_cannot_hide_missing_login(self):
        self.second_axis()
        self.put("a.xml", suite())
        self.put("b.xml", suite(OTHER, platform="windows"))
        good, bad = self.check()
        self.assertTrue(good["ok"])
        self.assertFalse(bad["ok"])
        self.assertIn("MISSING_CASE", self.codes(bad))
        self.assertEqual(bad["required"][0]["observations"], [])

    def test_identity_does_not_collapse_classes_or_parameters(self):
        self.put("a.xml", suite(LOGIN.replace("auth", "other") +
                                LOGIN.replace("login", "login[2]")))
        self.assertIn("MISSING_CASE", self.codes(self.check()[0]))

    def test_skip_is_distinct_from_absence_and_partial_skip_from_all(self):
        for extra in ("", OTHER):
            with self.subTest(extra=extra):
                self.put("a.xml", suite(SKIP + extra))
                row = self.check()[0]
                self.assertIn("SKIPPED_CASE", self.codes(row))
                self.assertNotIn("MISSING_CASE", self.codes(row))
                self.assertEqual("ALL_SKIPPED" in self.codes(row), not extra)

    def test_extra_required_case_can_be_in_another_shard(self):
        self.plan["axes"][0].update(reports=["a.xml", "b.xml"], required=[["auth", "logout"]])
        self.put("a.xml", suite(LOGIN))
        self.put("b.xml", suite(OTHER))
        self.assertTrue(self.check(0)[0]["ok"])

    def test_failed_and_errored_are_observations_not_missing(self):
        for tag, result in (("failure", "failed"), ("error", "error")):
            with self.subTest(tag=tag):
                self.put("a.xml", suite(LOGIN.replace('/>', f'><{tag}/></testcase>')))
                row = self.check()[0]
                self.assertIn("TEST_PROBLEM", self.codes(row))
                self.assertNotIn("MISSING_CASE", self.codes(row))
                self.assertEqual(row["required"][0]["observations"][0]["outcome"], result)

    def test_missing_report_does_not_stop_other_axes(self):
        self.second_axis()
        self.put("b.xml", suite(platform="windows"))
        missing, good = self.check()
        self.assertIn("MISSING_REPORT", self.codes(missing))
        self.assertTrue(good["ok"])

    def test_empty_report_is_not_all_skipped(self):
        self.put("a.xml", suite(""))
        codes = self.codes(self.check()[0])
        self.assertIn("EMPTY_REPORT", codes)
        self.assertNotIn("ALL_SKIPPED", codes)

    def test_axis_and_run_fields_are_compared_independently(self):
        for key, wrong in (("run", "old"), ("attempt", "1"),
                           ("version", "3.120"), ("platform", "mac")):
            with self.subTest(key=key):
                self.put("a.xml", suite(**{key: wrong}))
                row = self.check()[0]
                self.assertIn("WRONG_" + key.upper(), self.codes(row))
                self.assertEqual(row["required"][0]["observations"][0]["outcome"], "passed")

    def test_different_attempts_cannot_complete_each_other(self):
        self.plan["axes"][0].update(reports=["a.xml", "b.xml"], required=[["auth", "logout"]])
        self.put("a.xml", suite(LOGIN, attempt="1"))
        self.put("b.xml", suite(OTHER))
        row = self.check()[0]
        self.assertIn({"report": "a.xml", "code": "WRONG_ATTEMPT"}, row["issues"])

    def test_sibling_suites_must_each_have_context(self):
        self.put("a.xml", "<testsuites>" + suite() +
                 "<testsuite>" + OTHER + "</testsuite></testsuites>")
        self.assertIn("UNBOUND", self.codes(self.check()[0]))

    def test_suite_metadata_inherits_but_cannot_be_overridden(self):
        nested = "<testsuite>" + LOGIN + "</testsuite>"
        self.put("a.xml", "<testsuites>" + suite(nested) + "</testsuites>")
        self.assertTrue(self.check(0)[0]["ok"])
        self.put("a.xml", suite(suite(attempt="1")))
        self.assertIn("WRONG_ATTEMPT", self.codes(self.check()[0]))

    def test_case_property_cannot_override_suite(self):
        conflict = '<properties><property name="matrix.platform" value="other"/></properties>'
        self.put("a.xml", suite(LOGIN.replace("/>", ">" + conflict + "</testcase>")))
        self.assertIn("WRONG_PLATFORM", self.codes(self.check()[0]))

    def test_report_shared_by_path_invalidates_both_claims(self):
        self.second_axis("a.xml")
        self.put("a.xml", suite())
        for row in self.check():
            self.assertIn("SHARED_PATH", self.codes(row))
            self.assertFalse(row["ok"])

    def test_report_copied_to_different_path_invalidates_both_claims(self):
        self.second_axis()
        self.put("a.xml", suite())
        self.put("b.xml", suite())
        for row in self.check():
            self.assertIn("SAME_CONTENT", self.codes(row))
            self.assertFalse(row["ok"])

    def test_repeat_cannot_be_resolved_by_picking_last(self):
        self.plan["axes"][0]["reports"].append("b.xml")
        self.put("a.xml", suite(SKIP))
        self.put("b.xml", suite())
        row = self.check()[0]
        self.assertIn("DUPLICATE_CASE", self.codes(row))
        self.assertEqual([o["outcome"] for o in row["required"][0]["observations"]],
                         ["skipped", "passed"])

    def test_surefire_retries_are_not_clean_passes(self):
        for tag in ("flakyFailure", "flakyError", "rerunFailure", "rerunError"):
            with self.subTest(tag=tag):
                self.put("a.xml", suite(LOGIN.replace("/>", f"><{tag}/></testcase>")))
                row = self.check()[0]
                self.assertIn("RETRY", self.codes(row))
                self.assertEqual(row["required"][0]["observations"][0]["outcome"], "retry")

    def record(self, path="a.xml", attempt="2", **kwargs):
        return self.cli("record", "matrix/" + path, "--platform", "linux",
                        "--version", "3.12", "--run", "r7", "--attempt", attempt, **kwargs)

    def test_utf8_bom_in_plan_and_receipt(self):
        self.put("a.xml", f"<testsuite>{LOGIN}</testsuite>")
        self.assertEqual(self.record().returncode, 0)
        receipt = self.data / "a.xml.witness.json"
        receipt.write_bytes(b"\xef\xbb\xbf" + receipt.read_bytes())
        plan = self.put("plan.json", "\ufeff" + json.dumps(self.plan))
        result = self.cli("check", plan, "--json")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(json.loads(result.stdout)["axes"][0]["reports"][0]["binding"], "receipt")

    def test_plain_report_needs_context_and_record_binds_original_bytes(self):
        raw = ("<testsuite>" + LOGIN + "</testsuite>").encode()
        xml = self.put("a.xml", raw.decode())
        self.assertIn("UNBOUND", self.codes(self.check()[0]))
        result = self.record()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(xml.read_bytes(), raw)
        file = self.data / "a.xml.witness.json"
        expected = {"platform": "linux", "version": "3.12", "run": "r7", "attempt": 2,
                    "sha256": hashlib.sha256(raw).hexdigest()}
        self.assertEqual(json.loads(file.read_bytes()), expected)
        self.assertEqual(self.check(0)[0]["reports"][0]["binding"], "receipt")
        self.assertEqual(self.record(attempt="3").returncode, 2)
        self.assertEqual(json.loads(file.read_bytes()), expected)
        xml.write_bytes(raw + b" ")
        self.assertIn("DIGEST_MISMATCH", self.codes(self.check()[0]))

    def test_receipt_cannot_hide_conflicting_embedded_context(self):
        self.put("a.xml", suite(attempt="1"))
        self.assertEqual(self.record().returncode, 0)
        self.assertIn("WRONG_ATTEMPT", self.codes(self.check()[0]))

    def test_even_two_receipts_cannot_make_a_copy_independent(self):
        self.second_axis()
        for path, platform in (("a.xml", "linux"), ("b.xml", "windows")):
            self.put(path, "<testsuite>" + LOGIN + "</testsuite>")
            p = self.cli("record", "matrix/" + path, "--platform", platform,
                         "--version", "3.12", "--run", "r7", "--attempt", "2")
            self.assertEqual(p.returncode, 0, p.stderr)
        for row in self.check():
            self.assertEqual(self.codes(row), {"SAME_CONTENT"})

    def invalid(self, plan):
        self.put("plan.json", plan if isinstance(plan, str) else json.dumps(plan))
        result = self.cli("check", "matrix/plan.json", "--json")
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertEqual(json.loads(result.stdout)["error"], "INVALID_PLAN")

    def test_refuse_plans_that_can_go_green_vacuously_or_by_typo(self):
        for field, value in (("axes", []), ("required", []), ("attempt", True),
                             ("attempt", 0), ("run", ""), ("require", [["auth", "test"]]),
                             ("required", [["auth", "login"]] * 2),
                             ("required", [["auth", ""]]), ("required", ["ab"]),
                             ("axes", self.plan["axes"] * 2)):
            with self.subTest(field=field, value=value):
                self.invalid({**self.plan, field: value})
        self.invalid('{"run":"duplicate",' + json.dumps(self.plan)[1:])
        self.invalid("[]")

    def test_bad_axis_or_path_is_a_plan_error(self):
        axis = self.plan["axes"][0]
        for field, value in (("reports", []), ("version", 3.1), ("platform", " \n"),
                             ("reports", ["../s.xml"]), ("reports", ["./a.xml"]),
                             ("reports", ["/a.xml"]), ("reports", ["C:\\a.xml"]),
                             ("reports", ["a//a.xml"]), ("reports", ["a.xml:alt"]),
                             ("reports", ["a/*.xml"]), ("typo", "abc")):
            with self.subTest(field=field, value=value):
                self.invalid({**self.plan, "axes": [{**axis, field: value}]})

    def test_report_links_cannot_leave_the_selected_root(self):
        outside = self.base / "outside.xml"
        outside.write_text(suite(), encoding="utf-8")
        try:
            (self.data / "a.xml").symlink_to(outside)
        except OSError as exc:
            self.skipTest(str(exc))
        self.assertIn("UNSAFE_PATH", self.codes(self.check()[0]))

    def test_broken_or_incomplete_receipt_blocks_embedded_pass(self):
        self.put("a.xml", suite())
        for invalid in ("{}", "not-json", '{"attempt":true}', '{"run": "SECRET_TEXT"}'):
            with self.subTest(invalid=invalid):
                self.put("a.xml.witness.json", invalid)
                row = self.check()[0]
                self.assertIn("INVALID_RECEIPT", self.codes(row))
                self.assertNotIn("SECRET_TEXT", json.dumps(row))

    def test_unsafe_malformed_and_unsupported_reports_fail_locally(self):
        entries = (
            "<testsuite>", "not XML", "<different>" + suite() + "</different>",
            '<!DOCTYPE testsuite [<!ENTITY custom "hidden">]>' + suite(),
            suite('<testcase/>'), suite('<testcase name=" "/>'),
            suite(LOGIN.replace("/>", "><unknown/></testcase>")),
            suite(LOGIN.replace("/>", ' status="unknown"/>')),
            suite('<hidden>' + LOGIN + '</hidden>'),
            suite(LOGIN.replace("/>", "><skipped/><failure/></testcase>")),
            suite('<system-out>' + LOGIN + '</system-out>' + OTHER),
            suite().replace("<testsuite>", '<testsuite skipped="1">'),
            suite().replace("<testsuite>", '<testsuite tests="0">'),
            suite().replace("<testsuite>", '<testsuite disabled="1">'),
            suite().replace("matrix.version", "matrix.platform"),
        )
        for data in entries:
            with self.subTest(data=data[:60]):
                self.put("a.xml", data)
                row = self.check()[0]
                self.assertIn("INVALID_REPORT", self.codes(row))

    def test_reject_deeply_nested_xml_without_traceback(self):
        self.put("a.xml", "<testsuite>" * 1100 + suite() + "</testsuite>" * 1100)
        self.assertIn("INVALID_REPORT", self.codes(self.check()[0]))

    def test_status_notrun_cannot_count_as_a_pass(self):
        for status in ('status="notrun"', 'result="suppressed"', 'status="skipped"'):
            with self.subTest(status=status):
                self.put("a.xml", suite(LOGIN.replace("/>", " " + status + "/>")))
                self.assertIn("ALL_SKIPPED", self.codes(self.check()[0]))

    def test_separate_artifact_root_and_human_output_no_logs(self):
        self.put("plan.json", json.dumps(self.plan))
        self.put("dir/a.xml", suite(LOGIN + "<system-err>RAW_TRACE</system-err>"))
        result = self.cli("check", "matrix/plan.json", "--root", "matrix/dir")
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("1/1", result.stdout)
        self.assertIn("login", result.stdout)
        self.assertIn("a.xml", result.stdout)
        self.assertNotIn("RAW_TRACE", result.stdout)
        self.assertIn("PASSED", result.stdout)

    def test_unfamiliar_execution_flags_never_mean_passed(self):
        for attribute in ('skipped="true"', 'executed="false"', 'retries="2"',
                          'state="ignored"', 'retryCount="1"', 'passed="false"'):
            with self.subTest(attribute=attribute):
                self.put("a.xml", suite(LOGIN.replace("/>", " " + attribute + "/>")))
                self.assertIn("INVALID_REPORT", self.codes(self.check()[0]))

    def test_allow_routine_location_attributes(self):
        attrs = ' file="test_login.py" line="26" timestamp="2026-01-01" time="0.01"'
        self.put("a.xml", suite(LOGIN.replace("/>", attrs + "/>")))
        self.assertTrue(self.check(0)[0]["ok"])

    def test_case_metadata_cannot_hide_another_case_or_outcome(self):
        for hidden in ("<testcase name='another'><failure/></testcase>", "<skipped/>",
                       "<testsuite/>", "<rerunError/>"):
            with self.subTest(hidden=hidden):
                self.put("a.xml", suite(LOGIN.replace(
                    "/>", "><properties>" + hidden + "</properties></testcase>")))
                self.assertIn("INVALID_REPORT", self.codes(self.check()[0]))

    def test_unstructured_outcome_text_is_not_a_pass(self):
        self.put("a.xml", suite(LOGIN.replace("/>", ">skipped</testcase>")))
        self.assertIn("INVALID_REPORT", self.codes(self.check()[0]))

    def test_valid_unicode_record_round_trips_at_context_length_limit(self):
        value = "汉" * 1024
        self.put("a.xml", "<testsuite>" + LOGIN + "</testsuite>")
        self.plan["run"] = value
        self.plan["axes"][0].update(platform=value, version=value)
        result = self.cli("record", "matrix/a.xml", "--platform", value,
                          "--version", value, "--run", value, "--attempt", "2")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.check(0)[0]["ok"])

    def test_status_hidden_on_suite_is_not_ignored(self):
        self.put("a.xml", suite().replace("<testsuite>", '<testsuite executed="false">'))
        self.assertIn("INVALID_REPORT", self.codes(self.check()[0]))

    def test_repeated_cases_within_one_file_are_ambiguous(self):
        self.put("a.xml", suite(LOGIN + LOGIN))
        row = self.check()[0]
        self.assertIn("DUPLICATE_CASE", self.codes(row))
        self.assertEqual(len(row["required"][0]["observations"]), 2)

    def test_suppressed_disabled_count_is_nonexecution(self):
        xml = suite(LOGIN.replace("/>", ' status="notrun" result="suppressed"/>'))
        self.put("a.xml", xml.replace("<testsuite>", '<testsuite tests="1" disabled="1" skipped="0">'))
        row = self.check()[0]
        self.assertIn("ALL_SKIPPED", self.codes(row))
        self.assertIn("SKIPPED_CASE", self.codes(row))
        self.assertNotIn("MISSING_CASE", self.codes(row))
        self.assertEqual(row["reports"][0]["counts"], {"disabled": 1})

    def test_declared_disabled_without_observable_marker_still_blocks(self):
        self.put("a.xml", suite().replace("<testsuite>", '<testsuite disabled="1">'))
        self.assertIn("INVALID_REPORT", self.codes(self.check()[0]))

    def test_read_budget_not_replenished_by_overflow(self):
        names = [f"f{i}.xml" for i in range(10)]
        self.plan["axes"][0]["reports"] = names
        for name in names:
            path = self.put(name, suite())
            with path.open("ab") as stream:
                stream.truncate(16 * 1024 * 1024)
        row = self.check()[0]
        for report in row["reports"][8:]:
            self.assertNotIn("sha256", report)
            self.assertIn({"report": report["path"], "code": "BUDGET_EXCEEDED"}, row["issues"])

    def test_required_case_flood_keeps_bounded_observations_and_total(self):
        self.put("a.xml", suite(LOGIN * 1000))
        row = self.check()[0]
        self.assertIn("DUPLICATE_CASE", self.codes(row))
        case = row["required"][0]
        self.assertLessEqual(len(case["observations"]), 4)
        self.assertEqual(case["occurrences"], 1000)

    def test_receipt_must_match_expected_attempt_even_without_xml_properties(self):
        self.put("a.xml", "<testsuite>" + LOGIN + "</testsuite>")
        self.assertEqual(self.record(attempt="1").returncode, 0)
        self.assertEqual(self.codes(self.check()[0]), {"WRONG_ATTEMPT"})

    def test_multiple_suite_failures_on_an_unlisted_case_still_block(self):
        failure = OTHER.replace("/>", "><failure/><failure/></testcase>")
        self.put("a.xml", suite(LOGIN + failure))
        row = self.check()[0]
        self.assertEqual(row["reports"][0]["counts"], {"passed": 1, "failed": 1})
        self.assertIn("TEST_PROBLEM", self.codes(row))

    def test_per_axis_only_and_empty_classname(self):
        del self.plan["required"]
        self.plan["axes"][0]["required"] = [["", "login"]]
        self.put("a.xml", suite('<testcase name="login"/>'))
        self.assertTrue(self.check(0)[0]["ok"])

    def test_receipt_link_is_not_followed(self):
        self.put("a.xml", suite())
        self.assertEqual(self.record().returncode, 0)
        receipt = self.data / "a.xml.witness.json"
        outside = self.base / "elsewhere.json"
        receipt.rename(outside)
        try:
            receipt.symlink_to(outside)
        except OSError as exc:
            self.skipTest(str(exc))
        self.assertIn("INVALID_RECEIPT", self.codes(self.check()[0]))

    def test_change_to_file_bytes_blocks_full_matrix_even_with_complete_xml(self):
        self.put("a.xml", suite())
        self.assertEqual(self.record().returncode, 0)
        self.put("a.xml", suite() + "\n")
        self.assertEqual(self.codes(self.check()[0]), {"DIGEST_MISMATCH"})

    def test_duplicate_case_sample_cannot_hide_non_skip_later_in_file(self):
        self.put("a.xml", suite(SKIP * 8 + LOGIN))
        row = self.check()[0]
        self.assertIn("DUPLICATE_CASE", self.codes(row))
        self.assertNotIn("SKIPPED_CASE", self.codes(row))
        self.assertNotIn("ALL_SKIPPED", self.codes(row))

    def test_invalid_record_arguments_leave_no_receipt(self):
        self.put("a.xml", suite())
        self.assertEqual(self.record(attempt="0").returncode, 2)
        self.assertFalse((self.data / "a.xml.witness.json").exists())

    @unittest.skipUnless(hasattr(resource, "RLIMIT_FSIZE") and hasattr(signal, "SIGXFSZ"),
                         "requires POSIX file size limits")
    def test_failed_write_never_exposes_a_partial_receipt_and_retry_works(self):
        def limit_child_write():
            signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
            resource.setrlimit(resource.RLIMIT_FSIZE, (48, 48))

        raw = "<testsuite>" + LOGIN + "</testsuite>"
        xml = self.put("a.xml", raw)
        result = self.record(preexec_fn=limit_child_write)
        self.assertEqual(result.returncode, 2, result)
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(xml.read_bytes(), raw.encode())
        self.assertEqual(list(self.data.iterdir()), [xml])
        self.assertEqual(self.record().returncode, 0)
        self.assertTrue(self.check(0)[0]["ok"])

    def test_record_refuses_ambiguous_or_out_of_range_attempts(self):
        self.put("a.xml", suite())
        for index, value in enumerate(("1_2", "02", "+2", " 2", "٢", "2147483648")):
            with self.subTest(value=value):
                name = f"{index}.xml"
                self.put(name, suite())
                result = self.record(name, value)
                self.assertEqual(result.returncode, 2, result)
                self.assertIn("attempt", result.stderr)
                self.assertFalse((self.data / (name + ".witness.json")).exists())

    def test_maximum_attempt_survives_roundtrip(self):
        self.plan["attempt"] = 2147483647
        self.put("a.xml", "<testsuite>" + LOGIN + "</testsuite>")
        self.assertEqual(self.record(attempt="2147483647").returncode, 0)
        self.assertTrue(self.check(0)[0]["ok"])

    def test_failed_rerun_keeps_the_failure_signal(self):
        for markers, failed in (("<failure/><rerunFailure/>", True),
                                ("<error/><rerunError/>", True),
                                ("<flakyFailure/>", False), ("<flakyError/>", False)):
            with self.subTest(markers=markers):
                self.put("a.xml", suite(LOGIN.replace("/>", ">" + markers + "</testcase>")))
                row = self.check()[0]
                self.assertEqual(row["required"][0]["outcomes"], {"retry": 1})
                self.assertIn("RETRY", self.codes(row))
                self.assertEqual("TEST_PROBLEM" in self.codes(row), failed)

    def test_record_reveals_receipt_path_and_distinguishes_input_errors(self):
        missing = self.record()
        self.put("a.xml", suite())
        invalid = self.record(attempt="0")
        self.assertEqual((missing.returncode, invalid.returncode), (2, 2))
        self.assertIn("report", missing.stderr.lower())
        self.assertIn("attempt", invalid.stderr.lower())
        self.assertNotEqual(missing.stderr, invalid.stderr)
        result = self.record()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("a.xml.witness.json", result.stdout)
        receipt = self.data / "a.xml.witness.json"
        saved = receipt.read_bytes()
        again = self.record(attempt="3")
        self.assertEqual(again.returncode, 2)
        self.assertIn("already exists", again.stderr)
        self.assertEqual(receipt.read_bytes(), saved)
        self.assertEqual(sorted(p.name for p in self.data.iterdir()), ["a.xml", receipt.name])

    def test_guidance_can_run_the_example_directly_from_help(self):
        help_result = self.cli("--help")
        self.assertEqual(help_result.returncode, 0)
        samples = [line.strip() for line in help_result.stdout.splitlines()
                   if line.strip().startswith("python3 -I witness.py check examples/plan.json")]
        self.assertGreaterEqual(len(samples), 1)
        args = samples[0].split()[3:]
        run = subprocess.run([sys.executable, "-I", str(SCRIPT), *args],
                             cwd=SCRIPT.parent, capture_output=True, text=True, timeout=12)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("6/6", run.stdout)
        self.assertIn("examples/plan.json", self.cli().stderr)
        capture = self.cli("record", "--help")
        self.assertIn(".witness.json", capture.stdout)
        self.assertIn("producer", capture.stdout.lower())

    def test_guidance_invalid_root_and_valid_empty_directory_are_different(self):
        self.put("plan.json", json.dumps(self.plan))
        for path in ("absent", "matrix/plan.json"):
            with self.subTest(path=path):
                run = self.cli("check", "matrix/plan.json", "--root", path, "--json")
                self.assertEqual(run.returncode, 2)
                self.assertEqual(run.stderr, "")
                result = json.loads(run.stdout)
                self.assertEqual(result["error"], "INVALID_ROOT")
                self.assertIn("--root", result["detail"])
        (self.base / "empty").mkdir()
        row = self.check(1, "--root", "empty")[0]
        self.assertIn("MISSING_REPORT", self.codes(row))

    def test_empty_root_cannot_substitute_a_passing_report_from_cwd(self):
        self.put("a.xml", suite(LOGIN.replace("/>", "><failure/></testcase>")))
        (self.base / "a.xml").write_text(suite(), encoding="utf-8")
        self.assertIn("TEST_PROBLEM", self.codes(self.check(1)[0]))
        self.check(0, "--root", ".")
        for args in (("--root", ""), ("--root=",)):
            with self.subTest(args=args):
                result = self.cli("check", "matrix/plan.json", *args, "--json")
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stderr, "")
                error = json.loads(result.stdout)
                self.assertFalse(error["ok"])
                self.assertEqual(error["error"], "INVALID_ROOT")
                self.assertIn("--root", error["detail"])
                result = self.cli("check", "matrix/plan.json", *args)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, "")
                self.assertIn("INVALID_ROOT", result.stderr)

    def test_guidance_plan_errors_locate_syntax_or_axis(self):
        self.second_axis()
        self.plan["axes"][1]["version"] = 3.1
        for text, expected in (('{\n "axes": ]}', ["line 2", "column"]),
                               (json.dumps(self.plan), ["axis 2", "version", '"3.10"']),
                               ('{"run":"r","run":"s"}', ["duplicate"])):
            with self.subTest(expected=expected):
                self.put("plan.json", text)
                run = self.cli("check", "matrix/plan.json", "--json")
                self.assertEqual(run.returncode, 2)
                self.assertEqual(run.stderr, "")
                problem = json.loads(run.stdout)
                self.assertEqual(problem["error"], "INVALID_PLAN")
                for phrase in expected:
                    self.assertIn(phrase, problem["detail"])

    def test_guidance_unbound_explains_next_run_without_polluting_json(self):
        self.put("a.xml", "<testsuite>" + LOGIN + "</testsuite>")
        row = self.check()[0]
        self.assertEqual(row["issues"], [{"code": "UNBOUND", "report": "a.xml"}])
        run = self.cli("check", "matrix/plan.json")
        self.assertEqual(run.returncode, 1)
        self.assertIn("UNBOUND", run.stdout)
        self.assertIn("record", run.stdout)
        self.assertIn("producer", run.stdout)
        self.assertIn("next", run.stdout.lower())

    def test_guidance_repeated_reports_share_one_fix_hint(self):
        self.second_axis()
        self.put("a.xml", suite())
        self.put("b.xml", suite())
        self.put("plan.json", json.dumps(self.plan))
        run = self.cli("check", "matrix/plan.json")
        self.assertEqual(run.returncode, 1)
        self.assertEqual(run.stdout.count("SAME_CONTENT"), 2)
        self.assertEqual(run.stdout.lower().count("separate paths"), 1)

    def test_guidance_xml_diagnostic_locates_problem_without_quoting_content(self):
        self.second_axis()
        self.put("b.xml", suite(platform="windows"))
        for data, marker in (("<testsuite>\n<PRIVATE_LOG></testsuite>", "line 2"),
                             (suite().replace("<testsuite>", '<testsuite tests="9">'), "tests"),
                             (suite(LOGIN.replace("/>", ' executed="PRIVATE_LOG"/>')), "attribute")):
            with self.subTest(marker=marker):
                self.put("a.xml", data)
                bad, good = self.check()
                self.assertIn("INVALID_REPORT", self.codes(bad))
                self.assertIn(marker, bad["reports"][0].get("detail", ""))
                self.assertTrue(good["ok"])
                run = self.cli("check", "matrix/plan.json")
                self.assertEqual(run.returncode, 1)
                self.assertIn(marker, run.stdout)
                self.assertNotIn("PRIVATE_LOG", json.dumps(bad) + run.stdout + run.stderr)
