# AgentProof

从两个本地 Git 提交中找出值得复核的变更，给出对应提交、路径和证据。提示描述可观察到的代码变化，测试覆盖或行为是否改变由审阅者判断。

## 运行

需要 Python 3.10+ 和 Git，无需安装 Python 包。在**可信的 AgentProof 副本根目录**运行以下命令。Windows 使用 Python 启动器时可将 `python` 换成 `py -3`，Linux 可换成 `python3`。

```sh
python examples/demo.py
python examples/core_demo.py
python -m unittest discover -s tests -v
```

两个演示分别在新的临时目录创建合成 Git 仓库，调用实际 CLI 并核对结果，结束后自动清理。`demo.py` 复现三次测试比较。

| 变更 | 预期证据 | CLI 退出码 |
| --- | --- | --- |
| 仅增加注释 | 0 条提示 | 0 |
| 缩减断言、删除一个测试、给另一个测试加跳过装饰器 | AP-T001、AP-T002、AP-T003 各一条 | 0 |
| 候选测试文件有语法错误 | `incomplete` 指向候选文件和出错行 | 2 |

运行 `core_demo.py` 可以看到受保护文件的 Git 对象 ID、覆盖率阈值从 85 降到 70，以及宽泛捕获只执行 `pass` 的位置。这次比较产生 3 条提示并退出 `0`。随后仅加注释的比较产生 0 条提示，断言改为只检查非 `None` 的比较产生一条 AP-T004。最后重复定义阈值，CLI 标出 `.coveragerc` 不完整并退出 `2`。

检查自己的仓库时，把 `../project` 换成本地路径，`main` 换成可信基线，`feature` 换成候选提交。两个提交及其对象都应已在本地。省略 `--head` 时使用目标仓库的 `HEAD`。

```sh
python -m agentproof --repo "../project" --base main --head feature
python -m agentproof --repo "../project" --base main --head feature --format json
```

## 指定保护路径

在可信基线的仓库根目录提交 `.agentproof.json`，或由调用者重复传入 `--protect PATH`。两者取并集。候选提交中修改或删除策略不会改变这次比较的保护范围。

```json
{"protected_paths": [".github/workflows", "policy/release.txt"]}
```

```sh
python -m agentproof --repo "../project" --base main --head feature --protect docs/review
```

路径以仓库根为基准，区分大小写，使用 `/`。目录按完整路径段匹配，绝对路径、`..`、`*` 和 `?` 会报错。AP-P001 报告新增、删除、内容或 Git 模式变化，给出两端完整对象 ID 和模式。缺失端的 ID 和模式全为零。跨路径搬移分别报告受保护侧的删除或新增。

## 覆盖率阈值

Python 3.11 及以上可加 `--coverage-pyproject`，单独比较根目录 `pyproject.toml` 中 `[tool.coverage.report]` 的 `fail_under`。降低或移除会报告 AP-P002；无效 TOML、非字面数字等会报告比较不完整。JSON 用 `null` 表示没有可靠的 TOML 源码行号。它比较提交中各文件声明的数值，不判定测试运行实际使用哪个值，也不解析运行参数或环境变量。默认仍只检查 `.coveragerc`，无需安装依赖；在 Python 3.10 显式传入此选项会说明版本要求并退出 `2`。

AP-P002 检查根目录 `.coveragerc` 中显式的 `[report]` / `fail_under`。例如，两次提交从 `85` 调到 `80` 会报告 `lowered` 和两端的赋值行。删除键或文件单列为 `removed`，候选值与位置为 `null`。新设阈值、持平和上调都保持安静。

支持 UTF-8 INI 中 0 至 100 的十进制字面量，JSON 用字符串保留原数值精度。重复或无法解析的设置、继承的默认阈值、多行值及环境插值会给出不完整状态和退出码 `2`。该规则只描述这一文件中的配置变化，项目可能另从其他文件或命令行取值。

## 宽泛异常捕获

AP-C001 对比同路径 `.py` 文件中可唯一配对的函数或方法。已有 `try` 的保护体相同，或一条原有直接语句被唯一包装进新的 `try`，才比较异常处理。候选末尾的裸 `except`、`except Exception` 或 `except BaseException` 仅含 `pass`、`return` 或 `return None` 时，报告基线的 `try` 或原语句行，以及候选的 `except` 行。报告只记录捕获和兜底的类别。

首版要求函数签名相同，`try` 直接位于函数体中。既有宽泛静默处理、重复保护体、显式重绑定的异常类名及包含日志、抛出或恢复调用的处理体会略过。新文件、文件改名、嵌套控制流、`except*` 和带 `else` / `finally` 的结构留给人工复核。

## Python 测试规则

| 规则 | 触发条件 | 到哪里复核 |
| --- | --- | --- |
| AP-T001 | 同路径、同限定名测试自身作用域内的裸 `assert` 数量下降 | 候选定义行。JSON 同时给出基线行和前后数量 |
| AP-T002 | 已变更的测试路径中找不到与某个基线定义匹配的候选，含整文件删除 | 基线定义行。`head_line` 为 `null` |
| AP-T003 | 已匹配测试从无显式跳过变为有，或新增测试带有显式跳过 | 候选装饰器行。若是全新测试，`base_line` 为 `null` |

AP-T004 单独比较一种断言变化：对同一个普通形参，基线要求它与 `True` 或 `False` 是同一对象，候选只要求它不是 `None`。当形参取另一布尔值时，候选断言也能通过。该规则给出两端断言行，要求同路径、同限定名、相同定义头、无装饰器，函数体只有这一条无消息的断言。含调用、属性、等号、自定义真值、赋值或多条断言的对照均略过。

扫描名称符合 `test_*.py` 或 `*_test.py` 的已变更普通文件。识别顶层 `test_*` 函数以及顶层 `Test*` 类中的 `test_*` 方法，包括异步定义。跳过规则按语法识别 `@pytest.mark.skip` 和 `@unittest.skip`，也识别其调用形式和类装饰器。已跳过的测试只改原因不会重复提示。另外识别 `@pytest.mark.skipif(True, reason=...)`，仅限单个字面布尔条件和字面字符串理由。别名、其他条件跳过、运行时调用和 `self.assertEqual` 等方法在当前范围之外。

先按路径和限定名配对，再用函数语法树配对余下的定义。单纯搬移、改名、改变空白或注释可保留配对。重名定义和有多个可能搬移对象的相同实现会保守略过。同时改名和改签名、改函数体可能仍出现 AP-T002，需要结合 diff 复核。

**退出码** `0` 表示扫描完整，可以有提示。`2` 表示输入有误或扫描不完整。JSON 的 `base` / `head` 是完整提交 ID，`findings` 列出提示，`incomplete` 给出无法读取或解析的快照。提交无法解析等整体错误使用 `error`。参数写法错误时，用法说明会写到标准错误。若某个测试路径解析失败，仍展示已配对测试的证据，并暂停推断未配对测试的删除或新增跳过。其他独立规则可以在同一报告中给出结果。解析使用当前 Python 的语法版本。

工具只读取提交中的 Git 对象，用 Python AST 分析源码，不导入候选模块、不运行测试、不切换工作树，也不联网获取或上传源码。每次最多分析 250 个符合条件的 Python 变更路径（测试路径或同路径源码对），单个待读取的快照上限为 512 KiB。超限返回 `2`。Python 路径超限时，报告仍保留独立的保护路径和配置证据。`compared_files` 计数已比较的测试路径，`compared_python_pairs` 计数已比较的双版本 Python 文件。Python 规则将涉及符号链接、子模块等非普通文件的路径记入 `skipped_nonregular`。如果跳过的是测试路径，继续报告已配对定义的变化，但不推断未配对测试的删除或新增跳过。不会解析链接目标，单纯跳过不改变退出码。保护规则仍可比较它们的 Git 元数据，覆盖率配置则需要普通文件。未提交的改动不参与比较。

本项目为 vighzhen 的 AgentProof。请使用本仓库的源码，无需从 PyPI 安装同名软件。
