# JUnit Matrix Witness

[English](README.md) · [格式与诊断参考](docs/contract.md) · [已有方案对比](docs/prior-art.md)

**第 2 次尝试里，Windows 3.12 到底有没有登录用例的通过记录？**
其他平台多跑一次，也补不上这一格。这个离线命令行工具逐项核对平台、
版本和关键用例，同时核对批次与重跑序号。每个组合都会列出报告写了什么，
以及这些记录能否归到指定的那次运行。

## 快速开始

在仓库或解压后的目录中使用 Python 3.9 及以上版本。运行时只需标准库，
无需安装依赖，工具不会联网或查询账号。

```sh
python3 -I witness.py check examples/plan.json --root examples/good
python3 -I witness.py check examples/plan.json --root examples/gaps
```

两条命令使用同一份清单。第一条应核实 **6/6** 个组合，退出码为 0。
第二条故意保留异常，应核实 **1/6** 个组合，退出码为 1。示例中的平台名、
版本号和测试内容均为合成数据。

| 第二组样例 | 核验结果 |
| --- | --- |
| Linux 3.11 | 找到了指定登录用例的通过记录。 |
| Linux 3.12 | 用例总数正确，但实际跑的是登出，缺少登录。 |
| macOS 3.11 | 唯一的用例被跳过。 |
| macOS 3.12 | 缺少指定的 XML 文件。 |
| Windows 3.11 与 3.12 | 两份文件字节相同，来自上一次尝试，两个组合都无法核实。 |

运行 `python3 -I witness.py --help` 可查看这两条示例。核验受阻时，工具会在末尾
汇总排查建议。加上 `--json` 可获取逐项结果、报告摘要和问题代码。退出码 2 表示
参数、清单、报告根目录或记录操作有误。测试命令本身的退出码仍需单独检查。

## 用自己的报告

1. **先列清单。** 参考[示例](examples/plan.json)，明确写出每个预期组合和报告路径。
   不要从已收到的文件反推预期列表，否则缺失的组合会直接消失。
   顶层 `required` 对全部组合生效，各组合也能追加用例。用例按
   `[classname, name]` 精确匹配，缺少类名时写空字符串，参数后缀要保留。
2. **在产出端保留来源。** 可写入[示例 XML](examples/good/linux-3.12.xml)
   中的四个 `matrix.*` 属性。普通 JUnit 可以在干净的工作目录中生成报告后，
   立即用该任务的实际参数执行 `record`，生成同目录的 `linux.xml.witness.json`。
   该命令不改 XML，已有记录也不会被覆盖。
3. **分开收集文件。** 把每份 XML 和对应记录一起保存，避免合并同名路径。
   在核验端用可信清单执行 `check`，默认以清单所在目录为根目录。
   如果产物另外存放，用 `--root` 指定位置。要读取当前工作目录，请写
   `--root .`。若变量为空，`--root "$REPORT_DIR"` 会返回退出码 2。

要演练产出端流程，请在含 `witness.py` 的新目录中把下面的合成 XML 保存为
`linux.xml`，再把后面的清单保存为 `plan.json`。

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

尝试序号请写成 `2` 这样的十进制正整数，避免前导零、符号和分隔符。
产出目录需要支持硬链接，才能在写完后一次性生成正式回执并保留已有文件。
写入失败时可检查磁盘空间和权限后重试。

已有 XML 如果缺少来源信息，可先直接运行 `check`。工具会展示观察到的结果，
标记 `UNBOUND` 并返回 1。事后给旧文件补标签无法恢复原始出处。

## 如何理解结果

`OK` 表示各关键用例在指定组合和尝试中恰好有一条通过记录。每个指定文件都要有
未跳过的用例，且不能含失败、错误、重试标记或矛盾计数。同一组合内用例身份不能
重复。两个独立任务即使碰巧生成完全相同的文件，也会因无法区分来源而被阻断。
`BLOCKED` 下的 `observed PASSED` 只描述 XML 内容。

SHA-256 可以发现记录生成后文件内容发生变化。能同时替换 XML 和记录的人仍能伪造
结果。请保护计划和产出流程。工具无法独立确认真实机器、断言质量、记录前的新鲜度，
也不推断清单外的文件。兼容范围和排查方法见[详细说明](docs/contract.md)。

## 本地测试

```sh
python3 -I -B -m unittest discover -s tests -v
```

若环境已有 pytest，可再运行 `python3 -I -B tests/with_pytest.py`。
它会实际生成 JUnit 文件并调用核验命令。[MITNC-1.0 许可证](LICENSE)。
