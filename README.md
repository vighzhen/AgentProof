# AgentProof

离线比较两个 Git 提交，提示 Python 测试中的裸断言（bare assert）数量是否减少。这个 alpha 版本只提供可复核的提示，不鉴定代码作者，也不拦截提交。

## 使用

需要 Git 和 Python 3.10+，无需 API Key 或第三方依赖。在本仓库目录执行：

    python -m agentproof --repo path/to/your-repo --base BASE_COMMIT --head HEAD
    python -m agentproof --repo path/to/your-repo --base BASE_COMMIT --format json
    python -m unittest discover -s tests -v

用你信任的提交作为基线。如果在 CI 中检查其它分支，确保两个提交的对象都已经在本地。工具不执行被审查代码，不切换分支，不上传源码。扫描完整返回 0（即使有提示）；扫描不完整或参数错误返回 2。

## 当前范围

只检查两个提交间原路径修改的 Python 测试文件，且只比较同名、无歧义的测试函数及 Test 类方法。报告包含提交 ID、文件、函数起始行和前后计数。不比较已删除或改名的测试、unittest 断言、逻辑等价性、未提交更改及非普通文件；重构可能产生提示。JSON 格式目前仍可能变化。

这是 vighzhen 的 AgentProof；不要用 PyPI 上的同名包安装本项目。
