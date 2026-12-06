#!/usr/bin/env python3
"""Turn k6 summaries from scripts/bench-local.sh into benchmark numbers.

  bench_report.py step <summary.json> --target-rps N --hold DURATION
      -> one JSON row for that load step (steady-phase numbers + pass/fail)
  bench_report.py table <results-dir>
      -> Markdown table of every step plus the sustained capacity (the
         highest target rate whose steady phase met every threshold)

Only the *steady* phase (k6-load-test.js tags every request with its phase)
decides pass/fail; warmup/ramp p95 are reported separately as cold-start /
scale-up numbers. Standard library only.
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import re
import sys
from typing import Any, Dict, List, Optional

STEADY = "{phase:steady}"


def duration_seconds(text: str) -> float:
    m = re.fullmatch(r"(\d+(?:\.\d+)?)(ms|s|m|h)", text.strip())
    if not m:
        raise ValueError(f"bad duration: {text!r}")
    return float(m.group(1)) * {"ms": 0.001, "s": 1, "m": 60, "h": 3600}[m.group(2)]


def _metric(summary: Dict[str, Any], name: str) -> Dict[str, Any]:
    return (summary.get("metrics") or {}).get(name) or {}


def _value(summary: Dict[str, Any], name: str, key: str) -> Optional[float]:
    value = (_metric(summary, name).get("values") or {}).get(key)
    return float(value) if value is not None else None


def steady_thresholds_ok(summary: Dict[str, Any]) -> Optional[bool]:
    """True/False if any steady-phase threshold exists, else None."""
    results = []
    for name, metric in (summary.get("metrics") or {}).items():
        if STEADY in name:
            results.extend(bool(t.get("ok")) for t in (metric.get("thresholds") or {}).values())
    return all(results) if results else None


def analyze_step(summary: Dict[str, Any], target_rps: float, hold_seconds: float) -> Dict[str, Any]:
    steady_requests = _value(summary, f"http_reqs{STEADY}", "count")
    return {
        "target_rps": target_rps,
        "achieved_rps": round(steady_requests / hold_seconds, 1) if steady_requests and hold_seconds else None,
        "steady_requests": int(steady_requests) if steady_requests is not None else None,
        "p50_ms": _value(summary, f"http_req_duration{STEADY}", "med"),
        "p95_ms": _value(summary, f"http_req_duration{STEADY}", "p(95)"),
        "p99_ms": _value(summary, f"http_req_duration{STEADY}", "p(99)"),
        "error_rate": _value(summary, f"errors{STEADY}", "rate"),
        "throttled_rate": _value(summary, f"throttled{STEADY}", "rate"),
        "warmup_p95_ms": _value(summary, "http_req_duration{phase:warmup}", "p(95)"),
        "ramp_p95_ms": _value(summary, "http_req_duration{phase:ramp}", "p(95)"),
        "dropped_iterations": int(_value(summary, "dropped_iterations", "count") or 0),
        "passed": bool(steady_thresholds_ok(summary)),
    }


def capacity(rows: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Highest passing step. A step where k6 could not generate the load
    (dropped iterations) does not count as sustained."""
    passing = [r for r in rows if r.get("passed") and not r.get("dropped_iterations")]
    return max(passing, key=lambda r: r["target_rps"]) if passing else None


def _fmt(value: Optional[float], digits: int = 0, pct: bool = False) -> str:
    if value is None:
        return "—"
    return f"{value * 100:.2f}%" if pct else f"{value:.{digits}f}"


def render_table(rows: List[Dict[str, Any]], environment: Optional[Dict[str, Any]] = None) -> str:
    rows = sorted(rows, key=lambda r: r["target_rps"])
    lines = []
    if environment:
        lines.append("**Environment:** " + ", ".join(f"{k}: {v}" for k, v in environment.items()))
        lines.append("")
    lines += [
        "| Target req/s | Achieved req/s | p50 ms | p95 ms | p99 ms | Errors | Throttled | Ramp p95 ms | Dropped | Result |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        lines.append(
            f"| {r['target_rps']:.0f} | {_fmt(r['achieved_rps'], 1)} | {_fmt(r['p50_ms'])} | {_fmt(r['p95_ms'])} "
            f"| {_fmt(r['p99_ms'])} | {_fmt(r['error_rate'], pct=True)} | {_fmt(r['throttled_rate'], pct=True)} "
            f"| {_fmt(r['ramp_p95_ms'])} | {r['dropped_iterations']} | {'PASS' if r['passed'] else 'FAIL'} |"
        )
    best = capacity(rows)
    lines.append("")
    if best:
        lines.append(
            f"**Sustained capacity:** {best['target_rps']:.0f} req/s "
            f"(≈ {best['target_rps'] * 5:,.0f} users at 1 query / 5 s), "
            f"steady p95 {_fmt(best['p95_ms'])} ms, p99 {_fmt(best['p99_ms'])} ms, "
            f"errors {_fmt(best['error_rate'], pct=True)}."
        )
    else:
        lines.append("**Sustained capacity:** no step passed its steady-state thresholds.")
    return "\n".join(lines) + "\n"


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    step = sub.add_parser("step")
    step.add_argument("summary")
    step.add_argument("--target-rps", type=float, required=True)
    step.add_argument("--hold", required=True, help="steady-phase duration, e.g. 3m")
    table = sub.add_parser("table")
    table.add_argument("results_dir")
    args = parser.parse_args(argv)

    if args.command == "step":
        with open(args.summary, encoding="utf-8") as f:
            summary = json.load(f)
        print(json.dumps(analyze_step(summary, args.target_rps, duration_seconds(args.hold))))
        return 0

    rows = []
    for path in glob.glob(os.path.join(args.results_dir, "step-*.json")):
        with open(path, encoding="utf-8") as f:
            rows.append(json.load(f))
    environment = None
    env_path = os.path.join(args.results_dir, "environment.json")
    if os.path.exists(env_path):
        with open(env_path, encoding="utf-8") as f:
            environment = json.load(f)
    sys.stdout.write(render_table(rows, environment))
    return 0


if __name__ == "__main__":
    sys.exit(main())
