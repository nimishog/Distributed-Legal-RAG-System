import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import retrieval_eval as ev  # noqa: E402


def hit(passage_id, score=0.5):
    return {"id": f"chunk-{passage_id}-{score}", "text": "t", "score": score, "metadata": {"id": passage_id}}


def test_rank_passages_dedupes_chunks_of_the_same_passage():
    results = [hit("p1", 0.9), hit("p1", 0.8), hit("p2", 0.7), {"metadata": {}}, hit("p3", 0.6)]
    assert ev.rank_passages(results) == ["p1", "p2", "p3"]


def test_first_hit_rank():
    assert ev.first_hit_rank(["a", "b", "c"], "b") == 2
    assert ev.first_hit_rank(["a", "b"], "z") is None


def test_compute_metrics():
    ranks = [1, 3, 7, None]
    m = ev.compute_metrics(ranks, k_values=(1, 5, 10))
    assert m["recall@1"] == pytest.approx(0.25)
    assert m["recall@5"] == pytest.approx(0.50)
    assert m["recall@10"] == pytest.approx(0.75)
    assert m["mrr@10"] == pytest.approx((1 + 1 / 3 + 1 / 7) / 4)


def test_compute_metrics_empty():
    assert ev.compute_metrics([]) == {}


def test_percentile():
    assert ev.percentile([], 95) == 0.0
    assert ev.percentile([10, 20, 30, 40, 50], 50) == 30
    assert ev.percentile([10, 20, 30, 40, 50], 100) == 50


class _FakeGateway(BaseHTTPRequestHandler):
    """Returns the relevant passage at a rank encoded in the question text."""

    calls = 0

    def do_POST(self):  # noqa: N802
        type(self).calls += 1
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        assert self.path == "/api/search"
        question = body["question"]
        if question == "busy" and type(self).calls == 1:
            self.send_response(503)
            self.end_headers()
            return
        rank = int(question.split(":")[1]) if ":" in question else 0
        results = [hit(f"other-{i}") for i in range(1, rank)] + ([hit("gold")] if rank else [])
        payload = json.dumps({"results": results, "partial": False}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):
        pass


@pytest.fixture
def gateway():
    _FakeGateway.calls = 0
    server = HTTPServer(("127.0.0.1", 0), _FakeGateway)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


def test_end_to_end_against_fake_gateway(gateway, tmp_path, monkeypatch):
    monkeypatch.setattr(ev.time, "sleep", lambda s: None)
    qa = [
        {"id": 1, "question": "busy", "relevant_passage_id": "gold"},  # 503 once, then not found
        {"id": 2, "question": "q:1", "relevant_passage_id": "gold"},
        {"id": 3, "question": "q:4", "relevant_passage_id": "gold"},
        {"id": 4, "question": "q:0", "relevant_passage_id": "gold"},
    ]
    qa_file = tmp_path / "qa.json"
    qa_file.write_text(json.dumps(qa))

    assert ev.main(["--base-url", gateway, "--qa-file", str(qa_file), "--out-dir", str(tmp_path / "out")]) == 0

    [result_file] = list((tmp_path / "out").iterdir())
    result = json.loads(result_file.read_text())
    metrics = result["summary"]["metrics"]
    assert metrics["recall@1"] == pytest.approx(0.25)
    assert metrics["recall@5"] == pytest.approx(0.50)
    assert result["summary"]["not_retrieved"] == 2
    assert [q["rank"] for q in result["per_question"]] == [None, 1, 4, None]
