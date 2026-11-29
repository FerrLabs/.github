#!/usr/bin/env bash
set -euo pipefail

root=$(cd "$(dirname "$0")/../.." && pwd)
workflow="$root/.github/workflows/reusable-all-passed.yml"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

python3 - "$workflow" "$work/verdict.sh" <<'PY'
import sys, yaml
steps = yaml.safe_load(open(sys.argv[1], encoding="utf-8"))["jobs"]["verdict"]["steps"]
open(sys.argv[2], "w", encoding="utf-8").write(next(s["run"] for s in steps if "run" in s))
PY

failures=0

check() {
  local name=$1 expect=$2 needs=$3 allow=$4 must=$5 pattern=$6 status=0
  : > "$work/summary"
  NEEDS_JSON=$needs ALLOW_SKIPPED=$allow MUST_RUN=$must GITHUB_STEP_SUMMARY="$work/summary" \
    bash "$work/verdict.sh" > "$work/out" 2>&1 || status=$?
  local got=pass
  [ "$status" -eq 0 ] || got=fail
  if [ "$got" != "$expect" ]; then
    echo "FAIL $name: expected $expect, got $got (exit $status)"
    sed 's/^/    /' "$work/out"
    failures=$((failures + 1))
  elif [ -n "$pattern" ] && ! grep -qE -- "$pattern" "$work/out"; then
    echo "FAIL $name: output does not match /$pattern/"
    sed 's/^/    /' "$work/out"
    failures=$((failures + 1))
  elif ! grep -q '^### All passed' "$work/summary"; then
    echo "FAIL $name: no job summary written"
    failures=$((failures + 1))
  else
    echo "ok   $name"
  fi
}

ok='{"result":"success","outputs":{}}'
skip='{"result":"skipped","outputs":{}}'

check "all success" pass "{\"build\":$ok,\"test\":$ok}" "" "" 'All 2 needed jobs passed'
check "allowed skip" pass "{\"build\":$ok,\"docs\":$skip}" "docs" "" 'docs +skipped +pass: skip allowed'
check "allow list with commas and newlines" pass "{\"a\":$skip,\"b\":$skip,\"c\":$ok}" $'a,\n b' "c" ''
check "skip not allowed" fail "{\"build\":$ok,\"docs\":$skip}" "" "" 'Failing jobs: docs \(skipped\)'
check "must-run skipped" fail "{\"build\":$skip}" "" "build" 'build +skipped +fail: must run'
check "failure" fail "{\"build\":$ok,\"test\":{\"result\":\"failure\"}}" "" "" 'Failing jobs: test \(failure\)'
check "cancelled" fail "{\"test\":{\"result\":\"cancelled\"}}" "test" "" 'Failing jobs: test \(cancelled\)'
check "timed out" fail "{\"test\":{\"result\":\"timed_out\"}}" "" "" 'test \(timed_out\)'
check "unknown result" fail "{\"test\":{\"result\":\"neutral\"}}" "" "" 'test \(neutral\)'
check "several failures named" fail "{\"a\":{\"result\":\"failure\"},\"b\":$skip,\"c\":$ok}" "" "" 'Failing jobs: a \(failure\), b \(skipped\)'
check "empty object" fail '{}' "" "" 'empty or not a needs context'
check "empty string" fail '' "" "" 'empty or not a needs context'
check "malformed json" fail '{"build":' "" "" 'empty or not a needs context'
check "two documents" fail "{\"a\":$ok} {\"b\":$ok}" "" "" 'empty or not a needs context'
check "not an object" fail '["build"]' "" "" 'empty or not a needs context'
check "job without result" fail '{"build":{"outputs":{}}}' "" "" 'empty or not a needs context'
check "allow-skipped not in needs" fail "{\"build\":$ok}" "biuld" "" 'biuld is listed but not in needs'
check "must-run not in needs" fail "{\"build\":$ok}" "" "deploy" 'deploy is listed but not in needs'
check "job in both lists" fail "{\"build\":$ok}" "build" "build" 'build is in both allow-skipped and must-run'

if [ "$failures" -gt 0 ]; then
  echo "$failures case(s) failed"
  exit 1
fi
echo "all cases passed"
