# 同一份 Java 测试为何从通过变为跳过

`FeatureTest.java` 有两个用例。`alwaysPass` 始终通过；`requiresFeature` 在运行参数未打开时中止。两次运行不改测试源码，区别仅是 JVM 属性。

## Maven Surefire：一条命令复现

在可信的 AgentProof 副本根目录运行。需要 Bash、JDK 17+、Maven 和 Python 3.10+；如果 Maven 缓存里没有所需依赖，首次运行会下载它们。

```sh
bash examples/junit-assumption/verify-maven.sh
```

脚本使用固定的 Surefire 3.5.4 和 JUnit 5.11.0，对同一源码按 `true`、`false`、`true` 顺序运行，随后用真实 CLI 比较两组报告。关键输出是 `after: matched=2 findings=1` 和 `control: matched=2 findings=0`，以及三份原始 XML 的 SHA-256。脚本为每次运行使用独立临时目录，退出时清理；不会上传 XML 或修改 Java 测试源码。这个路径在 [GitHub Actions 的 Ubuntu 作业](https://github.com/vighzhen/AgentProof/actions/runs/46816347618)实际通过。不要把这次结果当作其他版本的兼容性证明。

## JUnit Platform Console：手动保留报告

在 AgentProof 仓库根目录执行。需要 Java 17+、Python 3.10+ 和本地 JUnit Platform Console Standalone 1.11.0 JAR。下方默认使用 JDK 的 `javac`。如果只有 Java 运行环境，可以把本地 Eclipse ECJ 3.40.0 JAR 的绝对路径赋给 `ECJ_JAR`；示例已在 Java 21 下用该分支复跑。两种方式都以 Java 17 为目标。

```sh
JUNIT_JAR=/absolute/path/to/junit-platform-console-standalone-1.11.0.jar
work="$(mktemp -d)"
mkdir "$work/classes"
if [ -n "${ECJ_JAR:-}" ]; then
  java -jar "$ECJ_JAR" -17 -cp "$JUNIT_JAR" -d "$work/classes" examples/junit-assumption/FeatureTest.java
else
  javac --release 17 -cp "$JUNIT_JAR" -d "$work/classes" examples/junit-assumption/FeatureTest.java
fi
for value in true false; do
  java -Dagentproof.demo.enabled="$value" -jar "$JUNIT_JAR" execute \
    --class-path "$work/classes" --select-class demo.FeatureTest \
    --reports-dir "$work/$value"
done
python -m agentproof.surefire --base "$work/true/TEST-junit-jupiter.xml" \
  --head "$work/false/TEST-junit-jupiter.xml" --scope demo/junit-console
```

核对 `comparison.matched` 为 2，且 `findings` 只有 `requiresFeature()` 的 `reported-pass → reported-skip`。把两侧都改成 `true` 的报告，`findings` 应为空。这个提示只描述运行结果，不能据此断定源码新增了跳过注解。

本节命令运行的是 JUnit Console，不是上节的 Maven Surefire。生成的 XML 可能带本机环境属性，不要将原始报告提交到仓库。
