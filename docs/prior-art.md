# When to use an existing tool

Suppose both jobs must run `auth.test_login`. Linux runs it twice and Windows
only runs `auth.test_logout`. The total count can even increase. To answer
the release question we need to match a specific case to each expected
platform, version, run and attempt **before** combining results.

| Project and primary documentation | Steps it already covers | What still needs checking for this example |
| --- | --- | --- |
| [junitparser](https://junitparser.readthedocs.io/en/latest/) | Read, modify and merge JUnit XML locally. Inspect case results in Python or run `verify` for failures and errors. The merge documentation leaves duplicate handling to the caller. | Provide an external list of expected combinations, bind results to their origins and check the exact required cases. |
| [dorny/test-reporter](https://github.com/dorny/test-reporter#inputs) | Read result paths or artifacts, count passed, failed and skipped tests, publish GitHub checks or job summaries. Fail on errors or an empty result set. | A nonempty report can still omit the one required case. Cross-check all jobs and attempts independently of GitHub. |
| [Codecov Test Analytics](https://docs.codecov.com/docs/test-analytics) | Upload JUnit XML with flags, group results, track timing, failure rates and flaky tests, and report failures on pull requests. | The documented workflow relies on uploaded results. We need a local decision from an explicit plan and the downloaded files alone. |
| [junit-integrity-gate](https://github.com/KanadeK/junit-integrity-gate) | Locally check an explicit shard list, observed counts, all-skipped reports and duplicate identities. File-scoped matching permits the same tests on separate platforms. | Its documented format treats properties as opaque. File-scoped duplicate checks cannot say which platform, version or attempt ran a required case. |
| [HonestCI](https://github.com/Chih-Kai-Wang/honest-ci) | Wrap a command to check report freshness, counts, skipped ratios and baseline drops. Export hashes and selected provenance. | Check required identities across the entire downloaded matrix even when counts are unchanged. Prefer HonestCI if the main question is freshness during execution. |
| [junit-flaky-check](https://github.com/INNERLUXES/junit-flaky-check) | Compare historical runs for flaky tests, repeated names, skips, empty runs and retry markers. | Enforce a single expected attempt across specific platform/version pairs. |

The comparison covers these documented interfaces. It makes no claim about
private integrations or every tool in existence. Only junitparser was also
run for this comparison. With version 5.0.3, `python -m junitparser verify`
returned 0 for each of three synthetic inputs (one skipped case, a different
passing case, the same passing XML path supplied twice) and 1 for a failing
case. These are appropriate results for its failure/error check.

## Why capture provenance before collection?

* A [reported artifact merge problem](https://github.com/actions/download-artifact/issues/395)
  illustrates why identical output paths can lose information. The
  [upload-artifact guide](https://github.com/actions/upload-artifact#not-uploading-to-the-same-artifact)
  recommends distinct names in a job matrix. Use separate directories even
  if all producers write `junit.xml`.
* [GitHub's variables reference](https://docs.github.com/en/actions/reference/workflows-and-actions/variables)
  distinguishes a run ID, which survives a rerun, from an incrementing attempt.
  A successful shard from attempt 1 cannot fill a hole in attempt 2 under
  this tool's policy.
* [Maven Surefire](https://maven.apache.org/surefire/maven-surefire-plugin/examples/rerun-failing-tests.html)
  can encode retries inside one case. A final success can carry previous failures.
* [pytest suite properties](https://docs.pytest.org/en/stable/how-to/output.html#record-testsuite-property)
  allow a producer to include context with the cases in the XML itself.

## 中文结论

只想查看失败和跳过次数，可以用上面的汇总工具。核对分片是否齐全、
总数是否可信，可先用 junit-integrity-gate。要在执行命令时验证产物新鲜度，
可以用 HonestCI。这里要回答的是另一个问题。
例如 Linux 多跑一次登录、Windows 只跑了登出，总数没有减少，
但 Windows 仍然缺少本次指定重跑的登录证据。为此需要逐一核对用例身份、
平台、版本、批次和尝试序号，并保留报告合并前的出处。以上链接是各项目
的一手资料，本次只对 junitparser 另做了本地实测。
