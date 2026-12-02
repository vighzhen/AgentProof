#!/usr/bin/env bash
set -euo pipefail
repo="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
cd -- "$repo"
work="$(mktemp -d)"
trap 'rm -rf -- "$work"' EXIT
cp -- examples/junit-assumption/{pom.xml,FeatureTest.java} "$work/"
java -version
mvn --version

# Run unchanged source three times. Copy output so XML identities remain unchanged.
for name in before after control; do
  value=true
  if [[ "$name" == after ]]; then value=false; fi
  mvn --batch-mode --no-transfer-progress -f "$work/pom.xml" \
    "-Dagentproof.demo.enabled=$value" test
  mv -- "$work/target/surefire-reports" "$work/$name"
done
for name in after control; do
  python -m agentproof.surefire --scope demo/maven-surefire \
    --base "$work/before/TEST-demo.FeatureTest.xml" \
    --head "$work/$name/TEST-demo.FeatureTest.xml" > "$work/$name.json"
done
python - "$work" <<'PY'
import hashlib
import json
from pathlib import Path
import sys

work = Path(sys.argv[1])
expected = {
    "after": [{"level": "advisory", "classname": "demo.FeatureTest",
               "name": "requiresFeature", "base": "reported-pass", "head": "reported-skip"}],
    "control": [],
}
for name, findings in expected.items():
    report = json.loads((work / f"{name}.json").read_text(encoding="utf-8"))
    if (report["comparison"] != {"matched": 2, "only_base": 0, "only_head": 0, "ambiguous": 0}
            or report["findings"] != findings):
        raise SystemExit(f"Unexpected Maven comparison: {name}")
    print(f"{name}: matched=2 findings={len(findings)}")
for name in ("before", "after", "control"):
    payload = (work / name / "TEST-demo.FeatureTest.xml").read_bytes()
    print(f"{name}: sha256={hashlib.sha256(payload).hexdigest()}")
PY
