"""Check exact JUnit cases for each expected platform, version and run attempt."""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
import xml.etree.ElementTree as ET


CONTEXT = ("platform", "version", "run", "attempt")
RETRIES = {"flakyFailure", "flakyError", "rerunFailure", "rerunError", "rerun"}
COMMON_ATTRS = {"name", "id", "file", "line", "time", "timestamp", "assertions", "url"}
SUITE_ATTRS = COMMON_ATTRS | {"hostname", "package", "tests", "skipped", "errors",
                              "failures", "disabled", "version", "log"}
CASE_ATTRS = COMMON_ATTRS | {"classname", "type_param", "value_param", "status",
                             "result", "outcome", "column"}
NON_EXECUTION = {"skipped", "disabled"}
RECEIPT = ".witness.json"
MIB = 1024 * 1024


class Invalid(ValueError):
    """Only constant diagnostics or trusted field ordinals may be displayed."""


def require(condition, message="invalid input"):
    if not condition:
        raise Invalid(message)


def regular_file(path, limit):
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode), "expected a regular file")
    require(info.st_size <= limit, "file too large")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    require(len(data) <= limit, "file too large")
    return data


def report_file(root, name):
    path = root
    for part in name.split("/"):
        path = path / part
        if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
            raise Invalid("link in report path")
    require(path.resolve().is_relative_to(root), "path outside report root")
    return path


def unique_object(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "duplicate JSON key")
    return obj


def read_object(path, limit):
    data = regular_file(path, limit)
    try:
        value = json.loads(data.decode("utf-8-sig"), object_pairs_hook=unique_object)
    except Invalid:
        raise
    except json.JSONDecodeError as exc:
        raise Invalid(f"invalid JSON at line {exc.lineno}, column {exc.colno}") from None
    except (ValueError, RecursionError):
        raise Invalid("expected valid UTF-8 JSON with bounded numbers and nesting") from None
    require(isinstance(value, dict), "expected a JSON object")
    return value


def label(value):
    return (isinstance(value, str) and 0 < len(value) <= 1024
            and value.isprintable() and bool(value.strip()))


def validate_context(context, where=""):
    require(label(context.get("run")), "run must be a nonblank string")
    require(label(context.get("platform")), f"{where}platform must be a nonblank string")
    require(label(context.get("version")), f'{where}version must be a string such as "3.10"')
    number = context.get("attempt")
    require(type(number) is int and 0 < number <= 2147483647,
            "attempt must be a positive 32-bit integer")


def validate_plan(plan):
    require(set(plan) <= {"run", "attempt", "required", "axes"}, "unknown plan field")
    axes = plan.get("axes")
    common = plan.get("required", [])
    require(isinstance(axes, list) and axes, "expected a nonempty axes list")
    require(isinstance(common, list), "required must be a list")
    pairs = set()
    reports = requirements = 0
    for i, axis in enumerate(axes, 1):
        where = f"axis {i}"
        require(isinstance(axis, dict) and
                set(axis) <= {"platform", "version", "reports", "required"},
                f"{where} has an invalid field")
        validate_context({**plan, **axis}, f"{where} ")
        pair = (axis["platform"], axis["version"])
        require(pair not in pairs, f"{where} repeats a platform/version pair")
        pairs.add(pair)
        files = axis.get("reports")
        require(isinstance(files, list) and files, f"{where} needs explicit reports")
        reports += len(files)
        require(reports <= 256, "plan exceeds 256 reports")
        for name in files:
            require(label(name) and not set('\\:*?"<>|').intersection(name)
                    and all(s not in ("", ".", "..") and not s.endswith((" ", "."))
                            for s in name.split("/")),
                    f"{where} needs literal relative report paths with forward slashes")
        extra = axis.get("required", [])
        require(isinstance(extra, list) and (common or extra), f"{where} needs required cases")
        requirements += len(common) + len(extra)
        require(requirements <= 10000, "plan exceeds 10000 case requirements")
        seen = set()
        for key in common + extra:
            require(isinstance(key, list) and len(key) == 2
                    and (key[0] == "" or label(key[0])) and label(key[1]),
                    f"{where} needs [classname, name] pairs")
            require(tuple(key) not in seen, f"{where} repeats a required case")
            seen.add(tuple(key))


def publish_receipt(path, metadata):
    """Expose only a complete receipt, without replacing a concurrent writer."""
    import tempfile

    payload = json.dumps(metadata, sort_keys=True, ensure_ascii=False) + "\n"
    pending = tempfile.NamedTemporaryFile(dir=path.parent, prefix=".witness-", delete=False)
    try:
        with pending:
            pending.write(payload.encode("utf-8"))
            pending.flush()
            os.fsync(pending.fileno())
        # A hard link creates the final name atomically and fails if it exists.
        os.link(pending.name, path)
    finally:
        Path(pending.name).unlink(missing_ok=True)


def record(args):
    metadata = {field: getattr(args, field) for field in CONTEXT}
    require(re.fullmatch(r"[1-9][0-9]{0,9}", args.attempt),
            "--attempt needs a positive decimal integer without signs or leading zeros")
    metadata["attempt"] = int(args.attempt)
    validate_context(metadata)
    try:
        data = regular_file(args.report, 16 * MIB)
    except FileNotFoundError:
        raise Invalid("report not found. Check the producer's XML path") from None
    except OSError:
        raise Invalid("cannot read the report. Check its path and permissions") from None
    metadata["sha256"] = hashlib.sha256(data).hexdigest()
    # Capture the bytes before transport. Validation happens at check time.
    path = Path(str(args.report) + RECEIPT)
    publish_receipt(path, metadata)
    return path


def compare(metadata, expected, problems):
    for key in CONTEXT:
        if key in metadata and str(metadata[key]) != str(expected[key]):
            problems.add("WRONG_" + key.upper())


def read_receipt(path, digest, expected, problems):
    try:
        obj = read_object(Path(str(path) + RECEIPT), 16384)
        require(set(obj) == {*CONTEXT, "sha256"})
        validate_context(obj)
        require(isinstance(obj["sha256"], str) and re.fullmatch("[a-f0-9]{64}", obj["sha256"]))
        compare(obj, expected, problems)
        if digest != obj["sha256"]:
            problems.add("DIGEST_MISMATCH")
        return True
    except FileNotFoundError:
        return False
    except (OSError, Invalid):
        problems.add("INVALID_RECEIPT")
        return False


class BoundedTree(ET.TreeBuilder):
    def __init__(self):
        super().__init__()
        self.depth = self.nodes = 0

    def doctype(self, name, pubid, system):
        raise Invalid("DTD not supported")

    def start(self, tag, attrs):
        self.depth += 1
        self.nodes += 1
        require(self.depth <= 64 and self.nodes <= 200000 and len(attrs) <= 128,
                "XML exceeds the depth, element or attribute limit")
        return super().start(tag, attrs)

    def end(self, tag):
        self.depth -= 1
        return super().end(tag)


def validate_structure(node):
    """Allow only the documented dialect in positions that can affect a verdict."""
    is_case = node.tag == "testcase"
    require(node.attrib.keys() <= (CASE_ATTRS if is_case else SUITE_ATTRS),
            "unsupported testcase attribute" if is_case else "unsupported suite attribute")
    require(not (node.text or "").strip(), "unexpected text inside a suite or testcase")
    for child in node:
        require(not (child.tail or "").strip(), "unexpected text after an XML element")
        if child.tag == "properties":
            require(all(prop.tag == "property" and not len(prop) for prop in child),
                    "expected simple property elements inside properties")
        elif child.tag in {"system-out", "system-err"}:
            require(not len(child), "expected text inside system-out or system-err")
        elif is_case:
            require(child.tag in {"skipped", "failure", "error"} | RETRIES,
                    "unsupported testcase result element")
            require(all(item.tag in {"system-out", "system-err", "stackTrace"}
                        and not len(item) for item in child), "unsupported nested result element")
        else:
            require(child.tag == "testsuite" or
                    (child.tag == "testcase" and node.tag == "testsuite"),
                    "unexpected suite child. Place each testcase directly inside a testsuite")


def context_at(node, inherited, expected, problems):
    validate_structure(node)
    local = {}
    for prop in node.iterfind("properties/property"):
        name = prop.get("name", "")
        if name.startswith("matrix."):
            key = name[7:]
            require(key in CONTEXT and key not in local and "value" in prop.attrib,
                    "unknown or repeated matrix property, or missing value attribute")
            local[key] = prop.get("value")
    # Check each declaration, even if a descendant supplies a different value.
    compare(local, expected, problems)
    return inherited | local.keys()


def outcome(case):
    tags = {child.tag for child in case}
    flags = {case.attrib[k].lower() for k in ("status", "result", "outcome") if k in case.attrib}
    skips = {"skipped", "notrun", "suppressed", "disabled", "ignored"}
    require(flags <= skips | {"run", "passed", "completed", "success"},
            "unsupported testcase status, result or outcome")
    skipped = "skipped" in tags or bool(flags & skips)
    require(not (skipped and tags & {"failure", "error"}), "case is both skipped and failed")
    if tags & RETRIES:
        return "retry"
    if flags & {"disabled", "suppressed", "notrun"}:
        return "disabled"
    if skipped:
        return "skipped"
    if "error" in tags:
        return "error"
    if "failure" in tags:
        return "failed"
    return "passed"


def check_counters(node, counts):
    observed = {"tests": sum(counts.values()), "skipped": counts["skipped"],
                "failures": counts["failed"], "errors": counts["error"],
                "disabled": counts["disabled"]}
    for field, count in observed.items():
        if field in node.attrib:
            raw = node.get(field)
            require(re.fullmatch(r"[0-9]{1,12}", raw) and int(raw) == count,
                    f"invalid {field} counter. Observed {count} in this suite")


def parse_cases(data, expected, receipt, problems):
    """Collect only structurally valid cases. Never interpret text logs as results."""
    cases = []
    root = ET.fromstring(data, parser=ET.XMLParser(target=BoundedTree()))
    require(root.tag in {"testsuites", "testsuite"}, "expected a testsuite or testsuites root")

    def visit(node, inherited):
        context = context_at(node, inherited, expected, problems)
        counts = Counter()
        for child in node:
            if child.tag == "testsuite":
                counts.update(visit(child, context))
            elif child.tag == "testcase" and node.tag == "testsuite":
                fields = context_at(child, context, expected, problems)
                if not receipt and len(fields) < len(CONTEXT):
                    problems.add("UNBOUND")
                key = (child.get("classname", ""), child.get("name"))
                require(key[1] and key[1].strip(), "missing or blank testcase name")
                result = outcome(child)
                if result == "retry" and any(item.tag in {"failure", "error"} for item in child):
                    problems.add("TEST_PROBLEM")
                cases.append((key, result))
                counts[result] += 1
        if not counts["retry"]:
            check_counters(node, counts)
        return counts

    counts = visit(root, set())
    return cases, counts


def inspect_report(root, name, expected, budget, seen, wanted, problems):
    report = {"path": name}
    try:
        path = report_file(root, name)
        available = min(16 * MIB, 128 * MIB - budget["bytes"])
        if path.lstat().st_size > available:
            problems.add("BUDGET_EXCEEDED")
            return report
        data = regular_file(path, available)
    except FileNotFoundError:
        problems.add("MISSING_REPORT")
        return report
    except (Invalid, OSError, RuntimeError):
        problems.add("UNSAFE_PATH")
        return report

    digest = report["sha256"] = hashlib.sha256(data).hexdigest()
    budget["bytes"] += len(data)
    receipt = read_receipt(path, digest, expected, problems)
    try:
        cases, counts = parse_cases(data, expected, receipt, problems)
    except (ET.ParseError, ValueError, LookupError, OverflowError) as exc:
        if isinstance(exc, ET.ParseError):
            line, column = exc.position
            report["detail"] = f"invalid XML at line {line}, column {column + 1}"
        elif isinstance(exc, Invalid):
            report["detail"] = str(exc)
        else:
            report["detail"] = "unsupported XML encoding or value"
        problems.add("INVALID_REPORT")
        return report
    report["binding"] = "receipt" if receipt else ("none" if "UNBOUND" in problems else "xml")
    report["counts"] = dict(counts)
    if not counts:
        problems.add("EMPTY_REPORT")
    elif set(counts) <= NON_EXECUTION:
        problems.add("ALL_SKIPPED")
    if counts["failed"] or counts["error"]:
        problems.add("TEST_PROBLEM")
    if counts["retry"]:
        problems.add("RETRY")
    for key, result in cases:
        if key in seen:
            problems.add("DUPLICATE_CASE")
        seen.add(key)
        if key in wanted:
            case = wanted[key]
            case["occurrences"] += 1
            case["outcomes"][result] += 1
            # Preserve counts for every record without repeating a long path
            # thousands of times in diagnostic output.
            if len(case["observations"]) < 4:
                case["observations"].append({"report": name, "outcome": result})
    return report


def check(plan, root):
    rows = []
    budget = Counter()
    by_path, by_digest = defaultdict(list), defaultdict(list)
    for axis in plan["axes"]:
        expected = {key: axis[key] if key in axis else plan[key] for key in CONTEXT}
        requirements = plan.get("required", []) + axis.get("required", [])
        wanted = {(cls, name): {"classname": cls, "name": name, "observations": [],
                                "occurrences": 0, "outcomes": Counter()}
                  for cls, name in requirements}
        row = {"platform": axis["platform"], "version": axis["version"],
               "required": list(wanted.values()), "reports": [], "issues": []}
        rows.append(row)
        seen = set()
        for path in axis["reports"]:
            problems = set()
            report = inspect_report(root, path, expected, budget, seen, wanted, problems)
            row["reports"].append(report)
            by_path[path].append((row, path))
            if "sha256" in report:
                by_digest[report["sha256"]].append((row, path))
            for code in sorted(problems):
                row["issues"].append({"report": path, "code": code})
        for key, case in wanted.items():
            if not case["occurrences"]:
                row["issues"].append({"code": "MISSING_CASE", "case": list(key)})
            elif set(case["outcomes"]) <= NON_EXECUTION:
                row["issues"].append({"code": "SKIPPED_CASE", "case": list(key)})

    # Resolve ownership only after seeing all claims. The first claimant can
    # be just as wrong as the second.
    for index, code in ((by_path, "SHARED_PATH"), (by_digest, "SAME_CONTENT")):
        for claims in index.values():
            if len(claims) > 1:
                for row, path in claims:
                    row["issues"].append({"report": path, "code": code})
    for row in rows:
        row["ok"] = not row["issues"]
    return {"schema": 1, "run": plan["run"], "attempt": plan["attempt"],
            "ok": all(row["ok"] for row in rows), "axes": rows}


HINTS = (
    ({"MISSING_REPORT"}, "Check --root and collect every listed XML file."),
    ({"UNSAFE_PATH"}, "Use readable, regular files below the report root without links."),
    ({"BUDGET_EXCEEDED"}, "Check the 16 MiB per-file and 128 MiB total XML limits."),
    ({"INVALID_REPORT"}, "Check XML structure and counters against docs/contract.md."),
    ({"INVALID_RECEIPT", "DIGEST_MISMATCH"}, "Restore the original XML and its matching .witness.json receipt."),
    ({"UNBOUND"}, "On the next run, embed matrix.* or use record at the producer before collection."),
    ({"SHARED_PATH", "SAME_CONTENT"}, "Use separate paths and embed each job's origin before collection."),
    ({"WRONG_PLATFORM", "WRONG_VERSION", "WRONG_RUN", "WRONG_ATTEMPT"},
     "Collect the planned platform and version from the requested run and attempt."),
    ({"RETRY", "DUPLICATE_CASE"}, "Keep attempts separate and check for overlapping shards."),
    ({"TEST_PROBLEM"}, "Inspect failures and errors in the original XML."),
    ({"EMPTY_REPORT", "ALL_SKIPPED", "SKIPPED_CASE"}, "Check discovery, filters and skip conditions."),
    ({"MISSING_CASE"}, "Check the exact classname and name, including parameter suffixes."),
)


def pretty(result):
    axes = result["axes"]
    count = sum(row["ok"] for row in axes)
    print(f"Run {result['run']} / attempt {result['attempt']}    {count}/{len(axes)} axes verified")
    codes = set()
    for row in axes:
        state = "OK" if row["ok"] else "BLOCKED"
        print(f"\n[{state}] {row['platform']}  {row['version']}")
        for case in row["required"]:
            title = f"{case['classname']} :: {case['name']}"
            if not case["observations"]:
                print(f"  MISSING   {title}")
            for obs in case["observations"]:
                print(f"  observed {obs['outcome'].upper():9} {title}    {obs['report']}")
            remaining = case["occurrences"] - len(case["observations"])
            if remaining:
                print(f"  ... {remaining} more records for this case")
        details = {r["path"]: r["detail"] for r in row["reports"] if "detail" in r}
        for issue in row["issues"]:
            codes.add(issue["code"])
            location = issue.get("report") or " :: ".join(issue["case"])
            print(f"  ! {issue['code']}    {location}")
            if issue["code"] == "INVALID_REPORT":
                print(f"    {details[location]}")
    if codes:
        print("\nNext steps")
        for group, hint in HINTS:
            if codes & group:
                print(f"  - {hint}")


SAMPLES = """Try the included examples from the project directory
  python3 -I witness.py check examples/plan.json --root examples/good
  python3 -I witness.py check examples/plan.json --root examples/gaps

Exit codes   0 verified or recorded    1 blocked    2 invalid input or I/O
The gaps example intentionally exits 1. See README.md or README.zh-CN.md."""


def input_error(args, code, detail):
    if args.json:
        print(json.dumps({"ok": False, "schema": 1, "error": code, "detail": detail}))
    else:
        print(f"{code}  {detail}", file=sys.stderr)
    return 2


def main():
    parser = argparse.ArgumentParser(description=__doc__, epilog=SAMPLES,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    audit = commands.add_parser("check", help="audit a plan and its listed reports",
                                description="Compare a trusted matrix plan to local JUnit XML.",
                                epilog=SAMPLES, formatter_class=argparse.RawDescriptionHelpFormatter)
    audit.add_argument("plan", type=Path, help="JSON plan listing expected jobs and exact test IDs")
    audit.add_argument("--root", help="report directory (default: plan directory)")
    audit.add_argument("--json", action="store_true", help="emit versioned JSON on stdout")
    capture = commands.add_parser(
        "record", help="create a digest receipt beside a producer's XML",
        description="At the producer, capture fresh XML before collection. "
                    "Create REPORT.witness.json once and preserve any existing receipt.")
    capture.add_argument("report", type=Path, help="completed JUnit XML file")
    capture.add_argument("--platform", required=True, help="actual job platform, e.g. linux")
    capture.add_argument("--version", required=True, help="exact version label, e.g. 3.10")
    capture.add_argument("--run", required=True, help="build ID shared by this matrix")
    capture.add_argument("--attempt", required=True, help="positive decimal attempt, starting at 1")
    if len(sys.argv) == 1:
        parser.print_help(file=sys.stderr)
        return 2
    args = parser.parse_args()
    if args.command == "record":
        try:
            path = record(args)
        except FileExistsError:
            capture.error("receipt already exists. Keep it and use a fresh run directory")
        except Invalid as exc:
            capture.error(str(exc))
        except OSError:
            capture.error("cannot save receipt. Check free space, write access and hard link support")
        print(f"Recorded {str(path)!r}")
        return 0
    try:
        plan = read_object(args.plan, MIB)
        validate_plan(plan)
    except Invalid as exc:
        return input_error(args, "INVALID_PLAN", str(exc))
    except OSError:
        return input_error(args, "INVALID_PLAN", "cannot open plan. Check its path and permissions")
    # Path("") becomes "." and could select unrelated reports in the caller's directory.
    if args.root == "":
        return input_error(args, "INVALID_ROOT",
                           "--root cannot be empty. Omit it for the plan directory "
                           "or use --root . for the current directory")
    try:
        root = (args.plan.parent if args.root is None else Path(args.root)).resolve(strict=True)
        if not root.is_dir():
            return input_error(args, "INVALID_ROOT", "--root must point to a directory")
    except (OSError, RuntimeError):
        return input_error(args, "INVALID_ROOT", "cannot open report directory. Check --root")
    result = check(plan, root)
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        pretty(result)
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    # A legacy console or redirected pipe must not turn a saved receipt or
    # a verified run into a failure just because a name cannot be printed.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="backslashreplace")
    sys.exit(main())
