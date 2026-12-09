"""Unit tests for the offline retrieval harness (no models, no corpus)."""

import importlib.util
import sys
from pathlib import Path

import pytest

EVAL = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(EVAL))

pytest.importorskip("numpy")
offline = pytest.importorskip("offline_eval")
cv = pytest.importorskip("cv_select")


def test_clean_text_drops_heading_marks_and_footnote_refs():
    text = "# 1.1 Introductory Remarks\n\n1. A study found it helps.[^1] More[^note-2] text."
    assert offline.clean_text(text) == "1.1 Introductory Remarks\n\n1. A study found it helps. More text."


def test_rrf_fuse_rewards_agreement_and_is_deterministic():
    fused = offline.rrf_fuse([[1, 2, 3], [4, 2, 5]])
    assert fused[0] == 2  # 2nd in both lists beats 1st in only one
    assert set(fused) == {1, 2, 3, 4, 5}
    assert offline.rrf_fuse([[5, 6], [6, 5]]) == [5, 6]  # exact tie -> lower index first


def test_rrf_weights_shift_the_order():
    assert offline.rrf_fuse([[1], [2]], weights=[1.0, 2.0])[0] == 2


def test_top_indices_orders_best_first():
    import numpy as np

    assert offline.top_indices(np.array([0.1, 0.9, 0.5, 0.7]), 3) == [1, 3, 2]


def test_dedupe_passages_keeps_first_occurrence():
    units = [offline.Unit("p1", "a"), offline.Unit("p2", "b"), offline.Unit("p1", "c")]
    assert offline.dedupe_passages([2, 0, 1], units) == ["p1", "p2"]


def test_title_units_prefix_title_once():
    docs = [{"text": "# 2.1 Title\n\nBody one.\n\nBody two.", "metadata": {"id": "p", "title": "2.1 Title"}}]
    units = offline.build_units(docs, "title")
    assert all(u.text.startswith("2.1 Title") for u in units)
    assert not any(u.text.startswith("2.1 Title\n2.1 Title") for u in units)


def test_wilson_interval_contains_estimate():
    lo, hi = offline.wilson(0.35, 100)
    assert lo < 0.35 < hi
    assert 0.25 < lo and hi < 0.46


def test_cross_validation_never_beats_a_constant_winner():
    # Config A is better on every question, so CV must pick it and match it.
    ids = [str(i) for i in range(20)]
    runs = {"A": {q: 1 for q in ids}, "B": {q: None for q in ids}}
    result = cv.cross_validate(runs, "recall@5", repeats=3)
    assert result["cv_estimate"] == 1.0
    assert result["naive_best_label"] == "A"


def test_cross_validation_discounts_lucky_noise():
    # 30 configurations that are all coin flips: the naive best looks good,
    # the CV estimate stays near the true 0.5.
    import random

    rng = random.Random(1)
    ids = [str(i) for i in range(100)]
    runs = {f"c{j}": {q: (1 if rng.random() < 0.5 else None) for q in ids} for j in range(30)}
    result = cv.cross_validate(runs, "recall@5", repeats=10)
    assert result["naive_best"] > 0.58
    assert abs(result["cv_estimate"] - 0.5) < 0.06
