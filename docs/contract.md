# Evidence contract

[English quick start](../README.md) · [中文快速开始](../README.zh-CN.md) · [Related tools](prior-art.md)

## Inputs

`python3 -I witness.py check PLAN [--root DIRECTORY] [--json]`

Use a trusted UTF-8 JSON object. Plans and receipts may start with a UTF-8
byte order mark (BOM). The [sample plan](../examples/plan.json)
lists six explicit pairs. The program never fills an expectation by
discovering files or guessing a platform from a filename.

| Key | Meaning |
| --- | --- |
| `run` | Nonblank string identifying one build. Use a value unique within your artifact collection. |
| `attempt` | Positive integer through 2147483647. A rerun must use a new number. |
| `axes` | Nonempty list. Each pair of `platform` and `version` strings appears once. Use strings even for numeric-looking versions such as `"3.10"`. |
| `axes[].reports` | Nonempty list of literal relative paths. Use forward slashes. No wildcards, drive prefixes, links, empty components, dot or parent components. |
| `required` and `axes[].required` | Optional lists of `[classname, name]` pairs. Concatenating both lists must yield at least one unique requirement per row, without repeats. |

Use `""` for an absent classname. Case, whitespace, Unicode and parameter
suffixes are significant. Suite names do not disambiguate cases. Unknown
keys and duplicate JSON keys are errors. Labels must be printable, at most
1,024 characters and nonblank except for the empty classname. The plan
directory is the default report root. A relative `--root` uses the calling
directory. To select that directory explicitly, use `--root .`. An empty
argument such as `--root ""`, a missing directory or a file in place of
a directory returns `INVALID_ROOT` with exit 2. An existing
directory with missing reports yields individual `MISSING_REPORT` findings.

### Option 1 · Embed context

Use direct `properties/property` children with `name` and `value` attributes.
The recognized names are `matrix.platform`, `matrix.version`, `matrix.run`
and `matrix.attempt`. Match the decimal attempt exactly, including no leading
zeroes. Properties on a wrapper or suite descend to that branch. A sibling
cannot supply missing context. A case may supply its own properties. Every
declaration must agree, even if the file also has a receipt. Repeated keys
on the same node and unknown `matrix.*` keys invalidate the file.

For a single-process pytest job you can use
[record_testsuite_property](https://docs.pytest.org/en/stable/how-to/output.html#record-testsuite-property)
in `conftest.py`. Set the two job variables explicitly in your runner and use
matching platform strings such as `linux`, `win32` and `darwin` in your plan.

```python
import os
import sys
import pytest

@pytest.fixture(scope="session", autouse=True)
def report_origin(record_testsuite_property):
    record_testsuite_property("matrix.platform", sys.platform)
    record_testsuite_property("matrix.version", f"{sys.version_info.major}.{sys.version_info.minor}")
    record_testsuite_property("matrix.run", os.environ["BUILD_ID"])
    record_testsuite_property("matrix.attempt", os.environ["BUILD_ATTEMPT"])
```

Generate XML with `python3 -m pytest --junitxml=junit.xml`. Inspect the actual
class and case names when setting up the trusted plan. The optional
[producer tests](../tests/with_pytest.py) exercise this path with synthetic
values. Other runners can use the same property names or a receipt.

### Option 2 · Capture a receipt at the producer

`python3 -I witness.py record REPORT --platform P --version V --run R --attempt N`

Use a fresh job directory and a completed, newly generated report. Capture
**before** copying, renaming or merging files. The command creates
`REPORT.witness.json` exclusively with `platform`, `version`, `run`, `attempt`
and the lowercase SHA-256 hex digest of the original bytes in `sha256`.
It does not evaluate XML or run tests. Collect the receipt with the XML.
If you rename either file, maintain the exact suffix relationship.

Pass `--attempt` in decimal ASCII digits without separators, a sign or leading
zeros. The producer writes and flushes a temporary file in the same directory,
then uses a hard link to create the final path exclusively. A failed write
leaves the final path available for a retry. A forced process termination
can leave a temporary `.witness-*` file. The directory must support hard links.
Success prints the receipt path.

An existing receipt must validate, even if the XML contains all four
properties. Missing receipts are acceptable only when each observed case
has embedded context. Partial reruns cannot borrow earlier successful
shards. To check just a rerun subset, write a plan explicitly limited to
those pairs and describe the result as partial.

## Interpretation

A pass requires exactly one successful observation for every required case
in each row. Each listed file must have at least one case outside the
skipped and disabled categories. The same test ID can appear on different
platforms. Repeated IDs within a pair are ambiguous even across separate
shards. A failure or error anywhere in a listed file blocks that row. A
reported error can occur during setup and cannot establish that the body ran.

| Code | What to check |
| --- | --- |
| `MISSING_REPORT`, `EMPTY_REPORT`, `ALL_SKIPPED` | Find the lost file, check test discovery or review skip conditions respectively. |
| `MISSING_CASE`, `SKIPPED_CASE` | No usable report contains the exact case, or every observation was skipped/disabled. Look for a report problem before changing a selector. |
| `UNBOUND` | Context is incomplete. Preserve it at the producer on the next run. |
| `WRONG_PLATFORM`, `WRONG_VERSION`, `WRONG_RUN`, `WRONG_ATTEMPT` | At least one origin field disagrees with the plan. Collect the correct attempt and split merged batches. |
| `SHARED_PATH`, `SAME_CONTENT` | Multiple claims share a path or have byte-identical contents. All claimants are blocked. Use separate paths and embed distinct origin properties before collection. |
| `INVALID_RECEIPT`, `DIGEST_MISMATCH` | A present receipt is malformed or unreadable, or the XML bytes changed. Restore the original pair. |
| `DUPLICATE_CASE`, `RETRY` | A test identity repeated within a pair, or XML contains retry history. Review shards and rerun policy. No last-result selection is applied. |
| `TEST_PROBLEM` | At least one failure or error was observed. Read the original XML locally. |
| `INVALID_REPORT` | Inconsistent counters, unsupported dialect, malformed XML, DTD or structural limit. |
| `UNSAFE_PATH`, `BUDGET_EXCEEDED` | An unreadable or unsafe path, or a file exceeding the remaining XML byte budget. |

### JSON and exit status

When a terminal or redirected text stream cannot encode a character in a
path or test name, the CLI prints a backslash escape for that character.
Receipts and parsed JSON retain the original names.

Exit 0 means all rows verified. Exit 1 means at least one blocked row.
Both return schema 1 with `ok`, `run`, `attempt` and ordered `axes`.
Each row includes its pair, `ok`, `reports`, `required` and `issues`. File
entries contain the path, digest when read, and counts and binding when
parsed. Binding names the available source (`xml`, `receipt` or `none`).
Always evaluate `ok` and `issues` before using observations as evidence.

A required case includes `occurrences`, an `outcomes` histogram and up to
four `observations` in report and document order. Each names a report and
an outcome. The possible values are `passed`, `failed`, `error`, `skipped`,
`disabled` and `retry`. Observations from a wrong attempt remain visible for
diagnosis. An invalid file contributes no usable cases.

Exit 2 indicates an invalid plan, root, invocation or recording failure.
For plan and root errors, `check --json` emits `ok: false`, `schema: 1`,
`error` (`INVALID_PLAN` or `INVALID_ROOT`) and `detail`. Individual invalid
reports can include a safe `detail` field with a location or cause.
Argument errors use stderr.

## Supported XML and limits

* A non-namespaced `testsuite` or `testsuites` root, with optional nested suites
  and direct `testcase` elements under suites. Text logs and simple properties
  are allowed. Case names must be nonblank. Unknown structure and unrecognized
  execution flags fail closed.
* Standard `failure`, `error` and `skipped` children are recognized. A bare case
  represents a pass. Accepted status, result or outcome values include
  `run`, `passed`, `completed`, `success`, `skipped`, `ignored`, `notrun`,
  `suppressed` and `disabled`. The last three count as disabled. The explicit
  attribute lists in [witness.py](../witness.py) bound this dialect.
* If declared, `tests`, `skipped`, `disabled`, `failures` and `errors` must
  match observed descendant counts. Several failures on one case count once.
  An error takes precedence over a failure. A skip combined with either is
  invalid. A retry marker (`flakyFailure`, `flakyError`, `rerunFailure`,
  `rerunError` or `rerun`) blocks the report regardless of final status.
  An explicit failure or error alongside a retry adds `TEST_PROBLEM` as
  well as `RETRY`. The observation remains `retry`. Aggregate counters
  containing retries are not used to validate it.
* The plan is limited to 1 MiB, 256 report entries and 10,000 expanded case
  requirements. Each receipt is limited to 16 KiB. XML is limited to 16 MiB per
  file and 128 MiB total. Each XML tree allows at most 200,000 elements, depth
  64 and 128 attributes per element. These are input limits, not a memory cap.
* Use a stable directory you control and a patched Python installation.
  The checker uses Python's ElementTree and rejects DTDs. It opens listed
  reports and adjacent receipts only. Concurrent changes are outside the
  model. Output includes trusted plan values and report hashes, excluding
  stack traces, captured logs and arbitrary XML property values.

## Limits of inference

Treat the expected plan, job and collection process as trusted inputs.
A digest detects a changed file relative to a surviving receipt. There is
no signature or remote attestation. An overwrite before capture, a
replacement of both files, a relabeled report with changed bytes or a retry
whose history was stripped may be undetectable. Byte-identical files can
also arise independently. A blocked result calls for investigation.
