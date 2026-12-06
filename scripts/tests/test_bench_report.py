import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import bench_report as br  # noqa: E402


def k6_summary(p95=250.0, steady_ok=True, steady_count=54000, dropped=0, error_rate=0.001):
    """Shape of k6's handleSummary data for the users_10k scenario."""
    return {
        "metrics": {
            "http_req_duration{phase:steady}": {
                "values": {"med": 80.0, "p(95)": p95, "p(99)": p95 * 2},
                "thresholds": {"p(95)<500": {"ok": steady_ok}},
            },
            "errors{phase:steady}": {"values": {"rate": error_rate}, "thresholds": {"rate<0.01": {"ok": True}}},
            "throttled{phase:steady}": {"values": {"rate": 0.0}, "thresholds": {"rate<0.01": {"ok": True}}},
            "http_reqs{phase:steady}": {"values": {"count": steady_count}, "thresholds": {"count>=0": {"ok": True}}},
            "http_req_duration{phase:warmup}": {"values": {"p(95)": 40.0}, "thresholds": {"p(95)<30000": {"ok": True}}},
            "http_req_duration{phase:ramp}": {"values": {"p(95)": 900.0}, "thresholds": {"p(95)<30000": {"ok": True}}},
            "dropped_iterations": {"values": {"count": dropped}},
            "http_req_duration": {"values": {"p(95)": 999.0}},  # whole run: must be ignored
        }
    }


def test_duration_seconds():
    assert br.duration_seconds("3m") == 180
    assert br.duration_seconds("30s") == 30
    assert br.duration_seconds("1.5h") == 5400
    with pytest.raises(ValueError):
        br.duration_seconds("3 minutes")


def test_analyze_step_uses_steady_phase_only():
    row = br.analyze_step(k6_summary(), target_rps=300, hold_seconds=180)
    assert row["achieved_rps"] == 300.0
    assert row["p95_ms"] == 250.0 and row["p99_ms"] == 500.0 and row["p50_ms"] == 80.0
    assert row["ramp_p95_ms"] == 900.0 and row["warmup_p95_ms"] == 40.0
    assert row["error_rate"] == 0.001
    assert row["passed"] is True


def test_failed_steady_threshold_fails_the_step():
    row = br.analyze_step(k6_summary(p95=1200, steady_ok=False), target_rps=2000, hold_seconds=180)
    assert row["passed"] is False


def test_summary_without_steady_thresholds_is_not_a_pass():
    assert br.analyze_step({"metrics": {}}, target_rps=10, hold_seconds=60)["passed"] is False


def test_capacity_picks_highest_passing_step_and_ignores_dropped_iterations():
    rows = [
        br.analyze_step(k6_summary(), 500, 180),
        br.analyze_step(k6_summary(), 1000, 180),
        br.analyze_step(k6_summary(dropped=1200), 1500, 180),          # generator-limited
        br.analyze_step(k6_summary(steady_ok=False), 2000, 180),
    ]
    assert br.capacity(rows)["target_rps"] == 1000
    assert br.capacity([rows[3]]) is None


def test_table_cli(tmp_path, capsys):
    for rps, ok in [(500, True), (1000, False)]:
        (tmp_path / f"step-{rps}.json").write_text(json.dumps(br.analyze_step(k6_summary(steady_ok=ok), rps, 180)))
    (tmp_path / "environment.json").write_text(json.dumps({"cpu": "Test CPU", "embedding_device": "cpu"}))
    assert br.main(["table", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "| 500 |" in out and "PASS" in out and "FAIL" in out
    assert "Sustained capacity:** 500 req/s" in out
    assert "2,500 users" in out
    assert "Test CPU" in out


def test_step_cli(tmp_path, capsys):
    path = tmp_path / "summary.json"
    path.write_text(json.dumps(k6_summary()))
    assert br.main(["step", str(path), "--target-rps", "300", "--hold", "3m"]) == 0
    assert json.loads(capsys.readouterr().out)["achieved_rps"] == 300.0
