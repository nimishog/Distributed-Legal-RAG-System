#!/usr/bin/env bash
# ==========================================
# Stepped local capacity benchmark.
#
# Runs k6 (scenario users_10k: warmup -> ramp -> steady -> rampdown) once per
# target rate, pinned to its own CPU threads, and records the steady-phase
# numbers for every step. The highest passing step is the sustained capacity.
#
# Start the benchmark stack first:  make bench-up   (GPU=1 for the GPU variant)
# Then:                             make bench-local
#
# Environment (all optional):
#   BASE_URL            gateway URL                       (http://localhost:8000)
#   BENCH_STEPS         target req/s, space separated     ("250 500 1000 1500 2000")
#   ENDPOINT            search (retrieval) | ask (RAG)     (search)
#   K6_CPUS             threads reserved for k6            (12-15)
#   WARMUP_DURATION / RAMP_DURATION / HOLD_DURATION / RAMPDOWN_DURATION
#                                                          (30s / 1m / 3m / 30s)
#   P95_THRESHOLD       steady p95 limit in ms             (500)
#   BENCH_STOP_ON_FAIL  stop after the first failing step  (1)
#   BENCH_COOLDOWN      seconds between steps              (20)
#   BENCH_OUT           results directory                  (bench-results/<UTC>-<endpoint>)
# ==========================================
set -euo pipefail

cd "$(dirname "$0")/.."

BASE_URL="${BASE_URL:-http://localhost:8000}"
BENCH_STEPS="${BENCH_STEPS:-250 500 1000 1500 2000}"
ENDPOINT="${ENDPOINT:-search}"
K6_CPUS="${K6_CPUS:-12-15}"
WARMUP_DURATION="${WARMUP_DURATION:-30s}"
RAMP_DURATION="${RAMP_DURATION:-1m}"
HOLD_DURATION="${HOLD_DURATION:-3m}"
RAMPDOWN_DURATION="${RAMPDOWN_DURATION:-30s}"
P95_THRESHOLD="${P95_THRESHOLD:-500}"
BENCH_STOP_ON_FAIL="${BENCH_STOP_ON_FAIL:-1}"
BENCH_COOLDOWN="${BENCH_COOLDOWN:-20}"
BENCH_OUT="${BENCH_OUT:-bench-results/$(date -u +%Y%m%dT%H%M%SZ)-${ENDPOINT}}"

die() { echo "error: $*" >&2; exit 1; }

command -v k6 >/dev/null || die "k6 is not installed (https://grafana.com/docs/k6/latest/set-up/install-k6/)"
command -v taskset >/dev/null || die "taskset is not installed (util-linux)"
command -v python3 >/dev/null || die "python3 is required"
[ "$(uname -s)" = "Linux" ] || die "taskset CPU pinning needs Linux"

# k6 opens one socket per active VU.
ulimit -n 65536 2>/dev/null || echo "warning: could not raise the open-file limit (ulimit -n $(ulimit -n))" >&2

code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 "$BASE_URL/health" || true)
[ "$code" = "200" ] || die "$BASE_URL/health returned ${code:-no response}; start the stack (make bench-up) and ingest (make ingest)"

mkdir -p "$BENCH_OUT"

# Record what was measured -- numbers without the machine are meaningless.
ready=$(curl -s --max-time 10 "$BASE_URL/ready" || echo '{}')
python3 - "$BENCH_OUT/environment.json" "$ready" <<'EOF'
import json, os, platform, subprocess, sys

def sh(cmd):
    try:
        return subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=10).stdout.strip()
    except Exception:
        return ""

ready = json.loads(sys.argv[2] or "{}")
env = {
    "cpu": sh("lscpu | sed -n 's/^Model name:[[:space:]]*//p'") or platform.processor(),
    "threads": os.cpu_count(),
    "memory_gb": round(int(sh("awk '/MemTotal/ {print $2}' /proc/meminfo") or 0) / 1024 / 1024, 1),
    "gpu": sh("nvidia-smi --query-gpu=name --format=csv,noheader 2>/dev/null | head -1") or "none",
    "kernel": platform.release(),
    "embedding_device": ready.get("embedding_device", "unknown"),
    "embedding_batching": ready.get("embedding_batching", "unknown"),
    "endpoint": os.environ.get("ENDPOINT", "search"),
    "stack_cpus": os.environ.get("STACK_CPUS", "0-11"),
    "k6_cpus": os.environ.get("K6_CPUS", "12-15"),
    "git_commit": sh("git rev-parse --short HEAD"),
}
json.dump(env, open(sys.argv[1], "w"), indent=2)
print("Environment:", ", ".join(f"{k}={v}" for k, v in env.items()))
EOF

echo "Endpoint /api/$ENDPOINT, steps: $BENCH_STEPS req/s; k6 pinned to CPUs $K6_CPUS"
echo "Phases per step: warmup $WARMUP_DURATION, ramp $RAMP_DURATION, steady $HOLD_DURATION, rampdown $RAMPDOWN_DURATION"
echo "Results: $BENCH_OUT"
echo

first=1
for rps in $BENCH_STEPS; do
  [ "$first" = 1 ] || { echo "cooling down ${BENCH_COOLDOWN}s..."; sleep "$BENCH_COOLDOWN"; }
  first=0
  echo "=== step: $rps req/s"

  # Enough pre-allocated VUs for ~250 ms latency at this rate; k6 grows
  # towards MAX_VUS if latency rises.
  prealloc=$(( rps / 4 > 50 ? rps / 4 : 50 ))
  set +e
  taskset -c "$K6_CPUS" k6 run --quiet \
    -e SCENARIO=users_10k -e ENDPOINT="$ENDPOINT" -e UNIQUE=true -e BASE_URL="$BASE_URL" \
    -e TARGET_RPS="$rps" -e WARMUP_RPS="$(( rps / 10 > 10 ? rps / 10 : 10 ))" \
    -e WARMUP_DURATION="$WARMUP_DURATION" -e RAMP_DURATION="$RAMP_DURATION" \
    -e HOLD_DURATION="$HOLD_DURATION" -e RAMPDOWN_DURATION="$RAMPDOWN_DURATION" \
    -e P95_THRESHOLD="$P95_THRESHOLD" -e PREALLOCATED_VUS="$prealloc" -e MAX_VUS="${MAX_VUS:-3000}" \
    -e SUMMARY_PATH="$BENCH_OUT/summary-$rps.json" \
    k6-load-test.js > "$BENCH_OUT/k6-$rps.log" 2>&1
  k6_status=$?
  set -e
  # k6 exits 99 when thresholds fail -- that is a result, not an error.
  if [ ! -f "$BENCH_OUT/summary-$rps.json" ]; then
    tail -20 "$BENCH_OUT/k6-$rps.log" >&2
    die "k6 produced no summary for $rps req/s (exit $k6_status); see $BENCH_OUT/k6-$rps.log"
  fi

  python3 scripts/bench_report.py step "$BENCH_OUT/summary-$rps.json" \
    --target-rps "$rps" --hold "$HOLD_DURATION" > "$BENCH_OUT/step-$rps.json"
  python3 - "$BENCH_OUT/step-$rps.json" <<'EOF'
import json, sys
r = json.load(open(sys.argv[1]))
fmt = lambda v, d=0: "-" if v is None else f"{v:.{d}f}"
print(f"   {'PASS' if r['passed'] else 'FAIL'}: achieved {fmt(r['achieved_rps'], 1)} req/s, "
      f"p50 {fmt(r['p50_ms'])} ms, p95 {fmt(r['p95_ms'])} ms, p99 {fmt(r['p99_ms'])} ms, "
      f"errors {fmt((r['error_rate'] or 0) * 100, 2)}%, dropped {r['dropped_iterations']}")
EOF

  if [ "$BENCH_STOP_ON_FAIL" = "1" ] && ! python3 -c "import json,sys; sys.exit(0 if json.load(open('$BENCH_OUT/step-$rps.json'))['passed'] else 1)"; then
    echo "   stopping: step failed (set BENCH_STOP_ON_FAIL=0 to run every step)"
    break
  fi
done

echo
python3 scripts/bench_report.py table "$BENCH_OUT" | tee "$BENCH_OUT/results.md"
echo "Saved $BENCH_OUT/results.md"
