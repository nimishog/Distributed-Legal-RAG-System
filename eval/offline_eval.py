"""Offline retrieval experiments on isaacus/legal-rag-bench.

Runs the whole retrieval pipeline in-process, with no Docker stack: build
retrieval units from the corpus (production chunking or a variant), embed
them, search exactly, optionally fuse with BM25 and rerank, and score with
the same functions as eval/retrieval_eval.py. Embeddings are cached on disk,
so after the first run of a model each experiment takes seconds.

Use it to choose a configuration, then confirm the winner on the real stack
with eval/retrieval_eval.py (the two should agree to within a few points;
the stack uses approximate HNSW search, this script exact search).

Query sets:
  test  the benchmark's 100 questions. Look at it sparingly: n=100 gives a
        95% margin of about +/-0.09, and tuning against it overfits.
  dev   synthetic questions from eval/make_devset.py. Tune on this.

Usage (from the repository root, with eval/.venv):
  eval/.venv/bin/python eval/offline_eval.py --model minilm --units prod
  eval/.venv/bin/python eval/offline_eval.py --model bge-small --units title \
      --retriever hybrid --rerank minilm-l6 --queries dev
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Sequence

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))  # rag_common
sys.path.insert(0, str(ROOT / "data_ingestion"))  # production chunker (package "src")
sys.path.insert(0, str(Path(__file__).resolve().parent))

from retrieval_eval import compute_metrics, first_hit_rank, rank_passages  # noqa: E402

CACHE = Path(__file__).resolve().parent / ".cache"
RESULTS = Path(__file__).resolve().parent / "results"
K_VALUES = (1, 3, 5, 10, 20, 50, 100)

BGE_QUERY = "Represent this sentence for searching relevant passages: "


@dataclass(frozen=True)
class ModelSpec:
    name: str
    query_prefix: str = ""
    doc_prefix: str = ""


# Prefixes follow each model card; a missing query prefix costs bge/arctic
# models several points.
MODELS: Dict[str, ModelSpec] = {
    "minilm": ModelSpec("sentence-transformers/all-MiniLM-L6-v2"),
    "bge-small": ModelSpec("BAAI/bge-small-en-v1.5", BGE_QUERY),
    # v1.5's model card says the query instruction is optional; compare both.
    "bge-small-noinst": ModelSpec("BAAI/bge-small-en-v1.5"),
    "bge-base-noinst": ModelSpec("BAAI/bge-base-en-v1.5"),
    "arctic-s-noinst": ModelSpec("snowflake/snowflake-arctic-embed-s"),
    "bge-base": ModelSpec("BAAI/bge-base-en-v1.5", BGE_QUERY),
    "bge-large": ModelSpec("BAAI/bge-large-en-v1.5", BGE_QUERY),
    "arctic-xs": ModelSpec("snowflake/snowflake-arctic-embed-xs", BGE_QUERY),
    "arctic-s": ModelSpec("snowflake/snowflake-arctic-embed-s", BGE_QUERY),
    "arctic-m": ModelSpec("snowflake/snowflake-arctic-embed-m", BGE_QUERY),
    "arctic-m-long": ModelSpec("snowflake/snowflake-arctic-embed-m-long", BGE_QUERY),
    "nomic": ModelSpec("nomic-ai/nomic-embed-text-v1.5", "search_query: ", "search_document: "),
    # Fine-tuned on Gemma-written questions (eval/finetune.py); a local ONNX
    # directory, loaded by rag_common.embedding.LocalOnnxModel.
    "arctic-s-ft": ModelSpec(str(Path(__file__).resolve().parent / ".cache" / "models" / "arctic-s-ft"), BGE_QUERY),
    "arctic-s-onnx": ModelSpec(str(Path(__file__).resolve().parent / ".cache" / "models" / "arctic-s-base"), BGE_QUERY),
    "jina-small": ModelSpec("jinaai/jina-embeddings-v2-small-en"),
    "jina-base": ModelSpec("jinaai/jina-embeddings-v2-base-en"),
    "mxbai-large": ModelSpec(
        "mixedbread-ai/mxbai-embed-large-v1", "Represent this sentence for searching relevant passages: "
    ),
}

RERANKERS: Dict[str, str] = {
    "minilm-l6": "Xenova/ms-marco-MiniLM-L-6-v2",
    "minilm-l12": "Xenova/ms-marco-MiniLM-L-12-v2",
    "bge-reranker-base": "BAAI/bge-reranker-base",
    "jina-tiny": "jinaai/jina-reranker-v1-tiny-en",
    "jina-turbo": "jinaai/jina-reranker-v1-turbo-en",
}


# ------------------------------------------------------------------ data

def load_corpus() -> List[dict]:
    """Corpus rows as production builds them (fetch_legal_data.py)."""
    import pyarrow.parquet as pq

    path = CACHE / "corpus.parquet"
    if not path.exists():
        raise SystemExit(f"{path} missing; download the corpus parquet first (see eval/README)")
    rows = pq.read_table(path).to_pylist()
    return [
        {
            "text": r["text"],
            "metadata": {
                "source": "legal-rag-bench",
                "title": r.get("title", ""),
                "id": str(r["id"]),
                "jurisdiction": "australia",
            },
        }
        for r in rows
        if r.get("text")
    ]


def load_queries(name: str) -> List[dict]:
    if name == "test":
        import pyarrow.parquet as pq

        rows = pq.read_table(CACHE / "qa.parquet").to_pylist()
    elif name == "dev":
        path = CACHE / "devset.json"
        if not path.exists():
            raise SystemExit(f"{path} missing; run eval/make_devset.py first")
        rows = json.loads(path.read_text())
    else:
        raise SystemExit(f"unknown query set {name!r}")
    return [{"id": r["id"], "question": r["question"], "relevant": str(r["relevant_passage_id"])} for r in rows]


# ------------------------------------------------------- retrieval units

# Production text preparation, so offline results describe what ships.
from rag_common.embedding import clean_text  # noqa: E402


@dataclass
class Unit:
    passage_id: str
    text: str  # what is embedded / indexed


def build_units(docs: Sequence[dict], strategy: str, chunk_size: int = 180, overlap: int = 30) -> List[Unit]:
    """Retrieval units.

    prod     production chunks, embedded as stored (the current system)
    title    production chunks as production embeds them (chunk["embed_text"]:
             cleaned, prefixed with the section title)
    passage  one unit per passage (cleaned, title included)
    """
    from src import chunker

    if strategy == "passage":
        return [Unit(d["metadata"]["id"], clean_text(d["text"])) for d in docs]

    chunker.CHUNK_SIZE, chunker.CHUNK_OVERLAP = chunk_size, overlap
    units: List[Unit] = []
    for doc in docs:
        for chunk in chunker.chunk_document(doc):
            pid = chunk["metadata"]["id"]
            if strategy == "prod":
                units.append(Unit(pid, chunk["text"]))
            elif strategy == "title":
                units.append(Unit(pid, chunk["embed_text"]))
            else:
                raise SystemExit(f"unknown unit strategy {strategy!r}")
    return units


# ------------------------------------------------------------- embedding

def _digest(*parts: str) -> str:
    h = hashlib.sha256()
    for p in parts:
        h.update(p.encode("utf-8"))
        h.update(b"\x00")
    return h.hexdigest()[:16]


_models: Dict[str, object] = {}


def _model(spec: ModelSpec):
    if spec.name not in _models:
        from rag_common.embedding import LocalOnnxModel, is_local_model

        if is_local_model(spec.name):
            _models[spec.name] = LocalOnnxModel(spec.name)
        else:
            from fastembed import TextEmbedding

            _models[spec.name] = TextEmbedding(model_name=spec.name)
    return _models[spec.name]


EMBED_PART = 1024  # texts per resumable cache part


def embed(spec: ModelSpec, texts: Sequence[str], prefix: str, kind: str) -> np.ndarray:
    """Unit-normalised embeddings, cached under eval/.cache/emb/.

    Large inputs are embedded in parts of EMBED_PART texts, each saved as it
    finishes, so an interrupted run resumes instead of starting over.
    """
    version = spec.name
    onnx = Path(spec.name) / "model.onnx"
    if onnx.exists():  # a local (fine-tuned) model: retraining invalidates the cache
        version += f"@{onnx.stat().st_size}:{int(onnx.stat().st_mtime)}"
    key = _digest(version, prefix, kind, *texts)
    stem = f"{spec.name.replace('/', '__')}-{kind}-{key}"
    path = CACHE / "emb" / f"{stem}.npy"
    if path.exists():
        return np.load(path)
    parts_dir = CACHE / "emb" / f"{stem}.parts"
    parts_dir.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    parts = []
    for n, start in enumerate(range(0, len(texts), EMBED_PART)):
        part_path = parts_dir / f"{n:05d}.npy"
        if part_path.exists():
            parts.append(np.load(part_path))
            continue
        batch = [prefix + t for t in texts[start:start + EMBED_PART]]
        part = np.vstack(list(_model(spec).embed(batch, batch_size=32))).astype(np.float32)
        np.save(part_path, part)
        parts.append(part)
        if len(texts) > EMBED_PART:
            done = min(start + EMBED_PART, len(texts))
            print(f"  {spec.name} {kind}: {done}/{len(texts)} ({time.perf_counter() - started:.0f}s)", flush=True)
    vectors = np.vstack(parts)
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    vectors /= norms
    np.save(path, vectors)
    for p in parts_dir.glob("*.npy"):
        p.unlink()
    parts_dir.rmdir()
    print(f"  embedded {len(texts)} {kind} texts with {spec.name} in {time.perf_counter() - started:.0f}s", flush=True)
    return vectors


# ------------------------------------------------------------- retrieval

_TOKEN = re.compile(r"[a-z0-9]+")
_STOP = frozenset(
    "a an and are as at be by for from has have he her his in is it its of on or she that the their them "
    "they this to was were which who will with would".split()
)


def tokenize(text: str) -> List[str]:
    return [t for t in _TOKEN.findall(text.lower()) if t not in _STOP]


def rrf_fuse(rankings: Sequence[Sequence], k: int = 60, weights: Optional[Sequence[float]] = None) -> List:
    """Reciprocal rank fusion of several best-first lists (unit indices or passage ids)."""
    weights = weights or [1.0] * len(rankings)
    scores: Dict = {}
    for ranking, w in zip(rankings, weights):
        for rank, idx in enumerate(ranking):
            scores[idx] = scores.get(idx, 0.0) + w / (k + rank + 1)
    return sorted(scores, key=lambda i: (-scores[i], i))


def top_indices(scores: np.ndarray, n: int) -> List[int]:
    n = min(n, len(scores))
    part = np.argpartition(-scores, n - 1)[:n]
    return part[np.argsort(-scores[part], kind="stable")].tolist()


def dedupe_passages(unit_order: Sequence[int], units: Sequence[Unit]) -> List[str]:
    return rank_passages([{"metadata": {"id": units[i].passage_id}} for i in unit_order])


@dataclass
class Config:
    model: str = "minilm"
    units: str = "prod"
    retriever: str = "dense"  # dense | bm25 | hybrid
    rerank: str = "none"
    rerank_depth: int = 50
    depth: int = 400  # units retrieved by the first stage
    chunk_size: int = 180
    overlap: int = 30
    bm25_weight: float = 1.0
    queries: str = "test"
    # LLM query rewriting (eval/rewrite_queries.py): none | issue | hyde,
    # combined with the original question by replace | concat | fuse (RRF).
    rewrite: str = "none"
    rewrite_combine: str = "fuse"
    rewrite_model: str = "gemma-4-26b-a4b-it"
    extra: dict = field(default_factory=dict)


def first_stage(cfg: Config, docs: Sequence[dict], strategy: str, questions: Sequence[str],
                as_document: bool = False) -> List[List[str]]:
    """Passage ids, best first, for each question from one unit strategy.
    as_document embeds the queries with the document prefix (HyDE passages)."""
    units = build_units(docs, strategy, cfg.chunk_size, cfg.overlap)
    cfg.extra.setdefault("n_units", {})[strategy] = len(units)
    rankings: List[List[List[int]]] = []  # per retriever, per query
    if cfg.retriever in ("dense", "hybrid"):
        spec = MODELS[cfg.model]
        D = embed(spec, [u.text for u in units], spec.doc_prefix, f"doc-{strategy}")
        Q = embed(spec, questions, spec.doc_prefix if as_document else spec.query_prefix, f"query-{cfg.queries}")
        S = Q @ D.T
        rankings.append([top_indices(S[i], cfg.depth) for i in range(len(questions))])
    if cfg.retriever in ("bm25", "hybrid"):
        from rank_bm25 import BM25Okapi

        bm25 = BM25Okapi([tokenize(u.text) for u in units])
        rankings.append([top_indices(np.asarray(bm25.get_scores(tokenize(q))), cfg.depth) for q in questions])
    if not rankings:
        raise SystemExit(f"unknown retriever {cfg.retriever!r}")

    if len(rankings) == 1:
        orders = rankings[0]
    else:
        orders = [
            rrf_fuse([rankings[0][i], rankings[1][i]], weights=[1.0, cfg.bm25_weight])[: cfg.depth]
            for i in range(len(questions))
        ]
    return [dedupe_passages(o, units) for o in orders]


def run(cfg: Config) -> dict:
    """cfg.units may name several strategies joined by "+" (e.g. "passage+title"):
    each ranks passages on its own and the passage rankings are fused with RRF."""
    docs = load_corpus()
    passage_text = {d["metadata"]["id"]: clean_text(d["text"]) for d in docs}
    queries = load_queries(cfg.queries)
    questions = [q["question"] for q in queries]

    # (query texts, embed as document?) per query variant; rankings of all
    # variants and unit strategies are fused with RRF.
    variants = [(questions, False)]
    if cfg.rewrite != "none":
        from rewrite_queries import load_rewrites

        rw = load_rewrites(cfg.queries, cfg.rewrite, cfg.rewrite_model)
        rewritten = [rw.get(str(q["id"]), q["question"]) for q in queries]
        cfg.extra["rewrites_missing"] = sum(str(q["id"]) not in rw for q in queries)
        hyde = cfg.rewrite == "hyde"
        if cfg.rewrite_combine == "replace":
            variants = [(rewritten, hyde)]
        elif cfg.rewrite_combine == "concat":
            variants = [([f"{q}\n{r}" for q, r in zip(questions, rewritten)], False)]
        elif cfg.rewrite_combine == "fuse":
            variants.append((rewritten, hyde))
        else:
            raise SystemExit(f"unknown --rewrite-combine {cfg.rewrite_combine!r}")

    views = [first_stage(cfg, docs, strategy, texts, as_doc)
             for strategy in cfg.units.split("+") for texts, as_doc in variants]
    if len(views) == 1:
        ranked = views[0]
    else:
        ranked = [rrf_fuse([v[i] for v in views]) for i in range(len(questions))]

    if cfg.rerank != "none":
        from fastembed.rerank.cross_encoder import TextCrossEncoder

        encoder = TextCrossEncoder(model_name=RERANKERS[cfg.rerank])
        started = time.perf_counter()
        for i, q in enumerate(questions):
            head = ranked[i][: cfg.rerank_depth]
            scores = list(encoder.rerank(q, [passage_text[p] for p in head]))
            order = sorted(range(len(head)), key=lambda j: -scores[j])
            ranked[i] = [head[j] for j in order] + ranked[i][cfg.rerank_depth:]
        cfg.extra["rerank_ms_per_query"] = round((time.perf_counter() - started) * 1000 / len(questions), 1)

    ranks = [first_hit_rank(r, q["relevant"]) for r, q in zip(ranked, queries)]
    metrics = compute_metrics(ranks, K_VALUES)
    lo, hi = wilson(metrics["recall@5"], len(ranks))
    return {
        "config": cfg.__dict__,
        "n_questions": len(queries),
        "n_units": cfg.extra.get("n_units"),
        "metrics": {k: round(v, 4) for k, v in metrics.items()},
        "recall@5_ci95": [round(lo, 3), round(hi, 3)],
        "per_question": [
            {"id": q["id"], "relevant_passage_id": q["relevant"], "rank": r, "top_passages": p[:10]}
            for q, r, p in zip(queries, ranks, ranked)
        ],
    }


def wilson(p: float, n: int, z: float = 1.96) -> tuple:
    """95% Wilson score interval for a proportion."""
    if n == 0:
        return (0.0, 0.0)
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (centre - half, centre + half)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--model", default="minilm", choices=sorted(MODELS))
    parser.add_argument("--units", default="prod",
                        help='prod | title | passage, or several joined by "+" to fuse their rankings')
    parser.add_argument("--retriever", default="dense", choices=["dense", "bm25", "hybrid"])
    parser.add_argument("--rerank", default="none", choices=["none", *sorted(RERANKERS)])
    parser.add_argument("--rerank-depth", type=int, default=50, help="passages re-scored by the reranker")
    parser.add_argument("--chunk-size", type=int, default=180)
    parser.add_argument("--overlap", type=int, default=30)
    parser.add_argument("--bm25-weight", type=float, default=1.0)
    parser.add_argument("--queries", default="test", choices=["test", "dev"])
    parser.add_argument("--label", default="", help="name for the results file")
    parser.add_argument("--rewrite", default="none", choices=["none", "issue", "hyde"])
    parser.add_argument("--rewrite-combine", default="fuse", choices=["replace", "concat", "fuse"])
    parser.add_argument("--rewrite-model", default="gemma-4-26b-a4b-it")
    args = parser.parse_args(argv)

    cfg = Config(
        model=args.model, units=args.units, retriever=args.retriever, rerank=args.rerank,
        rerank_depth=args.rerank_depth, chunk_size=args.chunk_size, overlap=args.overlap,
        bm25_weight=args.bm25_weight, queries=args.queries, rewrite=args.rewrite,
        rewrite_combine=args.rewrite_combine, rewrite_model=args.rewrite_model,
    )
    started = time.perf_counter()
    result = run(cfg)
    m = result["metrics"]
    lo, hi = result["recall@5_ci95"]
    print(
        f"{args.queries:4} {args.model:13} units={args.units:7} {args.retriever:6} "
        f"rw={args.rewrite}/{args.rewrite_combine if args.rewrite != 'none' else '-'} "
        f"R@1={m['recall@1']:.2f} R@5={m['recall@5']:.2f} [{lo:.2f}-{hi:.2f}] R@10={m['recall@10']:.2f} "
        f"R@50={m['recall@50']:.2f} R@100={m['recall@100']:.2f} MRR={m['mrr@100']:.3f} "
        f"({time.perf_counter() - started:.0f}s)"
    )
    RESULTS.mkdir(exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    rewrite = f"rw{args.rewrite}" + (f"-{args.rewrite_combine}" if args.rewrite != "none" else "")
    label = args.label or f"{args.queries}-{args.model}-{args.units}-{args.retriever}-{rewrite}"
    (RESULTS / f"offline-{label}-{stamp}.json").write_text(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
