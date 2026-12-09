"""Choose a retrieval configuration without overfitting the 100 test questions.

Picking the best of many configurations on the same 100 questions that
report its score overstates that score (the winner is partly the luckiest).
This script estimates the recall of the *selection procedure* instead:

  repeat R times: split the questions into 5 folds; for each fold, pick the
  configuration with the best metric on the other 4 folds and record its
  score on the held-out fold.

The mean held-out score is what to expect from "pick the best of these" on
new questions. It is compared with the naive best-on-all score; a large gap
means the comparison is mostly noise.

Usage:
  eval/.venv/bin/python eval/cv_select.py eval/results/offline-*.json
  eval/.venv/bin/python eval/cv_select.py --metric recall@5 FILE [FILE ...]
"""

from __future__ import annotations

import argparse
import json
import random
import statistics
import sys
from collections import Counter
from pathlib import Path
from typing import Dict, List, Optional, Sequence


def metric_value(ranks: Sequence[Optional[int]], metric: str) -> float:
    if not ranks:
        return 0.0
    name, k = metric.split("@")
    k = int(k)
    if name == "recall":
        return sum(1 for r in ranks if r is not None and r <= k) / len(ranks)
    if name == "mrr":
        return sum(1.0 / r for r in ranks if r is not None and r <= k) / len(ranks)
    raise ValueError(f"unknown metric {metric!r}")


def load_runs(paths: Sequence[str]) -> Dict[str, Dict[str, Optional[int]]]:
    """label -> {question id -> first-hit rank}. Later files win on label clashes."""
    runs: Dict[str, Dict[str, Optional[int]]] = {}
    for path in paths:
        data = json.loads(Path(path).read_text())
        if "per_question" not in data:
            continue
        cfg = data.get("config", {})
        label = (
            f"{cfg.get('model')}|{cfg.get('units')}|{cfg.get('retriever')}|{cfg.get('rerank')}"
            f"|d{cfg.get('rerank_depth')}|w{cfg.get('bm25_weight')}|c{cfg.get('chunk_size')}/{cfg.get('overlap')}"
            if cfg else Path(path).stem
        )
        runs[label] = {str(q["id"]): q["rank"] for q in data["per_question"]}
    return runs


def cross_validate(
    runs: Dict[str, Dict[str, Optional[int]]],
    metric: str = "recall@5",
    folds: int = 5,
    repeats: int = 50,
    seed: int = 0,
) -> dict:
    labels = sorted(runs)
    ids = sorted(set.intersection(*(set(r) for r in runs.values())))
    if not ids:
        raise SystemExit("the result files share no question ids")
    rng = random.Random(seed)
    held_out: List[float] = []
    picks: Counter = Counter()
    for _ in range(repeats):
        order = ids[:]
        rng.shuffle(order)
        for f in range(folds):
            test = order[f::folds]
            test_set = set(test)
            train = [q for q in order if q not in test_set]
            best = max(labels, key=lambda lab: (metric_value([runs[lab][q] for q in train], metric), lab))
            picks[best] += 1
            held_out.append(metric_value([runs[best][q] for q in test], metric))
    full = {lab: metric_value([runs[lab][q] for q in ids], metric) for lab in labels}
    return {
        "metric": metric,
        "n_questions": len(ids),
        "n_configs": len(labels),
        "cv_estimate": statistics.mean(held_out),
        "naive_best": max(full.values()),
        "naive_best_label": max(full, key=full.get),
        "most_picked": picks.most_common(3),
        "all": dict(sorted(full.items(), key=lambda kv: -kv[1])),
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("files", nargs="+")
    parser.add_argument("--metric", default="recall@5")
    parser.add_argument("--repeats", type=int, default=50)
    args = parser.parse_args(argv)

    result = cross_validate(load_runs(args.files), args.metric, repeats=args.repeats)
    print(f"{result['n_configs']} configurations, {result['n_questions']} questions, metric {result['metric']}")
    for label, value in result["all"].items():
        print(f"  {value:.3f}  {label}")
    print(f"naive best      {result['naive_best']:.3f}  ({result['naive_best_label']})")
    print(f"CV estimate     {result['cv_estimate']:.3f}  (expected score of picking the best on new questions)")
    print("most picked     " + ", ".join(f"{lab} x{n}" for lab, n in result["most_picked"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
