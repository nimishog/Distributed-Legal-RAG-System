#!/usr/bin/env python3
"""Retrieval benchmark: recall@k and MRR on isaacus/legal-rag-bench.

The benchmark ships 100 legal questions, each labelled with the corpus passage
that answers it (`relevant_passage_id`). This script sends every question to
the gateway's retrieval-only endpoint (POST /api/search -- embedding plus
sharded vector search, no LLM), maps the returned chunks back to their source
passages (chunk metadata `id`), and scores the ranking:

  recall@k  share of questions whose relevant passage is in the top k passages
  MRR@k     mean of 1/rank of the relevant passage (0 when outside the top k)

Several chunks can come from one passage, so chunks are de-duplicated to
passages in rank order before scoring. Ingest the FULL corpus first
(MAX_INGESTION_CHUNKS=0, the default); otherwise relevant passages may simply
be missing from the index.

Usage:
  python eval/retrieval_eval.py --base-url http://localhost:8000
  python eval/retrieval_eval.py --base-url https://<id>.lambda-url.ap-south-1.on.aws

Standard library only, so it runs anywhere without installing anything.
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from typing import Dict, List, Optional, Sequence

DATASET = "isaacus/legal-rag-bench"
ROWS_API = "https://datasets-server.huggingface.co/rows?dataset={dataset}&config=qa&split=test&offset={offset}&length=100"
K_VALUES = (1, 3, 5, 10)


# --------------------------------------------------------------- scoring

def rank_passages(results: Sequence[dict]) -> List[str]:
    """Source passage ids in rank order, de-duplicated (first occurrence wins)."""
    ranked: List[str] = []
    seen = set()
    for item in results:
        passage = str((item.get("metadata") or {}).get("id", "")).strip()
        if passage and passage not in seen:
            seen.add(passage)
            ranked.append(passage)
    return ranked


def first_hit_rank(ranked: Sequence[str], relevant: str) -> Optional[int]:
    """1-based rank of the relevant passage, or None if not retrieved."""
    for i, passage in enumerate(ranked, start=1):
        if passage == relevant:
            return i
    return None


def compute_metrics(ranks: Sequence[Optional[int]], k_values: Sequence[int] = K_VALUES) -> Dict[str, float]:
    """recall@k and MRR@max(k) over per-question first-hit ranks."""
    n = len(ranks)
    if n == 0:
        return {}
    metrics: Dict[str, float] = {}
    for k in k_values:
        metrics[f"recall@{k}"] = sum(1 for r in ranks if r is not None and r <= k) / n
    k_max = max(k_values)
    metrics[f"mrr@{k_max}"] = sum(1.0 / r for r in ranks if r is not None and r <= k_max) / n
    return metrics


def percentile(values: Sequence[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round(pct / 100 * (len(ordered) - 1))))
    return ordered[index]


# --------------------------------------------------------------- I/O

def http_json(url: str, payload: Optional[dict] = None, headers: Optional[dict] = None, timeout: float = 60.0) -> dict:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(url, data=data, method="POST" if data else "GET")
    request.add_header("Accept", "application/json")
    if data:
        request.add_header("Content-Type", "application/json")
    for name, value in (headers or {}).items():
        request.add_header(name, value)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def load_questions(qa_file: Optional[str]) -> List[dict]:
    if qa_file:
        with open(qa_file, encoding="utf-8") as f:
            return json.load(f)
    rows: List[dict] = []
    offset = 0
    while True:
        page = http_json(ROWS_API.format(dataset=DATASET, offset=offset))
        batch = [r["row"] for r in page.get("rows", [])]
        rows.extend(batch)
        if len(batch) < 100:
            break
        offset += 100
    return rows


def search(base_url: str, question: str, top_k: int, api_key: str, retries: int = 4) -> dict:
    headers = {"X-API-Key": api_key} if api_key else {}
    delay = 1.0
    for attempt in range(retries + 1):
        try:
            return http_json(f"{base_url.rstrip('/')}/api/search", {"question": question, "top_k": top_k}, headers)
        except urllib.error.HTTPError as e:
            # Busy/throttled/cold: back off and retry; anything else is fatal.
            if e.code in (429, 502, 503, 504) and attempt < retries:
                time.sleep(delay)
                delay *= 2
                continue
            raise
        except (urllib.error.URLError, TimeoutError):
            if attempt < retries:
                time.sleep(delay)
                delay *= 2
                continue
            raise
    raise RuntimeError("unreachable")


# --------------------------------------------------------------- main

def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base-url", default=os.getenv("BASE_URL", "http://localhost:8000"))
    parser.add_argument("--top-k", type=int, default=30,
                        help="chunks to retrieve per question (several chunks can map to one passage)")
    parser.add_argument("--qa-file", help="local JSON list of {id, question, relevant_passage_id} (default: download)")
    parser.add_argument("--out-dir", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "results"))
    parser.add_argument("--api-key", default=os.getenv("API_KEY", ""))
    parser.add_argument("--label", default="", help="free-text label stored with the results (e.g. 'local tcp')")
    args = parser.parse_args(argv)

    questions = load_questions(args.qa_file)
    print(f"Evaluating {len(questions)} questions against {args.base_url} (top_k={args.top_k})")

    per_question = []
    ranks: List[Optional[int]] = []
    latencies: List[float] = []
    partial = 0
    for i, q in enumerate(questions, start=1):
        started = time.perf_counter()
        response = search(args.base_url, q["question"], args.top_k, args.api_key)
        latencies.append((time.perf_counter() - started) * 1000)
        ranked = rank_passages(response.get("results", []))
        rank = first_hit_rank(ranked, str(q["relevant_passage_id"]))
        ranks.append(rank)
        partial += bool(response.get("partial"))
        per_question.append({
            "id": q.get("id"),
            "relevant_passage_id": q["relevant_passage_id"],
            "rank": rank,
            "top_passages": ranked[:10],
        })
        if i % 10 == 0:
            print(f"  {i}/{len(questions)}")

    metrics = compute_metrics(ranks)
    summary = {
        "dataset": DATASET,
        "label": args.label,
        "base_url": args.base_url,
        "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "questions": len(questions),
        "top_k_chunks": args.top_k,
        "metrics": metrics,
        "not_retrieved": sum(1 for r in ranks if r is None),
        "partial_responses": partial,
        "latency_ms": {
            "p50": percentile(latencies, 50),
            "p95": percentile(latencies, 95),
            "mean": statistics.fmean(latencies) if latencies else 0.0,
        },
    }

    print("\nRetrieval quality on legal-rag-bench (passage level)")
    for name, value in metrics.items():
        print(f"  {name:<10} {value:.3f}")
    print(f"  not retrieved in top {args.top_k} chunks: {summary['not_retrieved']}/{len(questions)}")
    print(f"  /api/search latency (client-side): p50 {summary['latency_ms']['p50']:.0f} ms, "
          f"p95 {summary['latency_ms']['p95']:.0f} ms")
    if partial:
        print(f"  WARNING: {partial} responses were partial (a shard was unreachable)")

    os.makedirs(args.out_dir, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = os.path.join(args.out_dir, f"retrieval-{stamp}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"summary": summary, "per_question": per_question}, f, indent=2)
    print(f"\nSaved {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
