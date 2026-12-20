# JUnit Matrix Witness

[中文快速开始](README.zh-CN.md) · [Input and output reference](docs/contract.md) · [Prior work](docs/prior-art.md)

**Did the login test actually appear as a pass on Windows 3.12 in attempt 2?**
A passing test elsewhere cannot answer that question. This offline Python CLI
checks a list of required JUnit cases for each platform and version, with
one expected run and attempt. It shows the recorded outcome separately from
whether the report can be attributed to that job.

## Quick start

Use Python 3.9 or newer from the repository or extracted archive. There are
no runtime packages to install, credentials to supply or network calls.

```sh
python3 -I witness.py check examples/plan.json --root examples/good
python3 -I witness.py check examples/plan.json --root examples/gaps
```

The first command verifies **6/6** pairs and exits 0. The second deliberately
verifies **1/6** and exits 1. Both read the same plan. All platform labels and
test data in the examples are synthetic.

| Pair in the second run | Evidence |
| --- | --- |
| Linux 3.11 | The required login case passed. |
| Linux 3.12 | The report has the right test count but contains logout instead of login. |
| macOS 3.11 | The only case was skipped. |
| macOS 3.12 | The expected XML file is missing. |
| Windows 3.11 and 3.12 | Two files have identical bytes from a previous attempt. Both claims are blocked. |

Run `python3 -I witness.py --help` to see both examples. Blocked checks
print suggested next steps once per problem type. Use `--json` to get the
verdict, issues, file digests, counts and per-case observations.
Exit 2 means an invalid plan, report root, invocation or recording
error. Keep your test runner's own exit status as a separate check.

## Check your own artifacts

1. **Write down the expected pairs before collecting files.** Start with
   [the example plan](examples/plan.json). Each list item names a platform,
   version and one or more explicit paths. The common `required` list applies to
   every pair. A row may add cases, such as a Windows-only filesystem check.
2. **Preserve origin at the producer.** Supply the four `matrix.*` properties
   in [this XML example](examples/good/linux-3.12.xml), or run `record` just
   after producing ordinary JUnit XML in a fresh directory. Pass actual job
   values. The command creates `linux.xml.witness.json` beside `linux.xml`,
   leaves the XML untouched and refuses to overwrite an existing receipt.
3. **Collect without merging.** Keep XML and receipts together. Check the
   complete list locally against a trusted plan and the intended attempt.
   Omit `--root` to read reports beside the plan or use `--root .` for the
   current directory. If `REPORT_DIR` is empty, `--root "$REPORT_DIR"` exits 2.

To try the producer workflow in a fresh directory with `witness.py`, save
this synthetic file as `linux.xml` and the plan below as `plan.json`.

```xml
<testsuite><testcase classname="auth" name="login"/></testsuite>
```

```json
{
  "run": "build-83",
  "attempt": 2,
  "required": [["auth", "login"]],
  "axes": [
    {"platform": "linux", "version": "3.12", "reports": ["linux.xml"]}
  ]
}
```

```sh
python3 -I witness.py record linux.xml --platform linux --version 3.12 --run build-83 --attempt 2
python3 -I witness.py check plan.json --json
```

Use a positive decimal attempt such as `2`. The producer directory must
support hard links so a complete receipt can be published without replacing
an existing one. If the write fails, check free space before retrying.

If your existing reports lack origin information, run `check` directly.
It will show what it found and return `UNBOUND`. Assigning labels after
collection cannot recover lost provenance.

## What a pass establishes

Each required identity appeared exactly once as a pass in the expected
context. Every listed report had a non-skipped case, consistent supported
counters and no failures, errors, retry markers or duplicate identities
within that pair. Byte-identical files are ambiguous even if legitimate
jobs happened to produce them independently.

A receipt binds the supplied labels to a SHA-256 digest. Anyone able to
replace both can fabricate evidence. The tool cannot establish machine
identity, assertion quality, report freshness before capture, or anything
about unlisted files. Protect the plan and the capture process. See the
[contract and troubleshooting guide](docs/contract.md) for supported XML
and conservative rejection rules.

## Test locally

```sh
python3 -I -B -m unittest discover -s tests -v
```

For an optional producer check, run `python3 -I -B tests/with_pytest.py` in
an environment with pytest installed. It generates fresh JUnit XML from
synthetic tests and invokes the same public CLI. [MITNC-1.0](LICENSE).

本分支中本项目有权授权的原创材料使用 [MITNC-1.0](LICENSE)。已发布的旧版、第三方组件和单独标注许可的快照，均保留各自的原许可。
