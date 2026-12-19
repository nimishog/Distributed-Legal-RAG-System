"""Fine-tune the embedding model on LLM-written questions (domain adaptation).

The benchmark's questions are long fact patterns; a small web-trained
embedding model was never trained to map those to Charge Book passages.
make_devset.py (with --exclude eval/.cache/devset.json) writes questions for
passages outside the dev and test sets; this script turns them into training
triples and fine-tunes snowflake-arctic-embed-s on them. It stays 384-d, so
the serving cost and the vector schema are unchanged.

Two steps, in two virtualenvs (the GPU training stack is kept out of the
light eval venv):

  # 1. positives and hard negatives, mined with the base model
  eval/.venv/bin/python eval/finetune.py prepare
  # 2. train on the GPU, export ONNX for rag_common.embedding.LocalOnnxModel
  eval/.venv-ft/bin/python eval/finetune.py train
  # 3. score it like any other model (dev is in-distribution for the
  #    generator, test is the honest number)
  eval/.venv/bin/python eval/offline_eval.py --model arctic-s-ft --units title --queries test

Leakage guard: training questions never come from passages that answer a
dev or test question, and prepare refuses if one does.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path
from typing import List, Optional, Sequence

EVAL = Path(__file__).resolve().parent
CACHE = EVAL / ".cache"
TRIPLES = CACHE / "finetune_triples.jsonl"
MODELS_DIR = CACHE / "models"
BASE_HF = "Snowflake/snowflake-arctic-embed-s"
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "


def prepare(pair_files: Sequence[str], seed: int) -> int:
    sys.path.insert(0, str(EVAL))
    import numpy as np
    from offline_eval import MODELS, build_units, embed, load_corpus, load_queries

    rows, seen = [], set()
    for f in pair_files:
        for r in json.loads(Path(f).read_text()):
            if r["question"] not in seen:
                seen.add(r["question"])
                rows.append(r)
    held_out = {str(q["relevant"]) for name in ("test", "dev") for q in load_queries(name)}
    leaked = [r for r in rows if str(r["relevant_passage_id"]) in held_out]
    if leaked:
        raise SystemExit(f"{len(leaked)} training questions come from dev/test passages; regenerate with --exclude")

    spec = MODELS["arctic-s"]
    units = build_units(load_corpus(), "title")
    D = embed(spec, [u.text for u in units], spec.doc_prefix, "doc-title")
    Q = embed(spec, [r["question"] for r in rows], spec.query_prefix, "query-train")
    S = Q @ D.T
    rng = random.Random(seed)
    triples = []
    for i, r in enumerate(rows):
        pid = str(r["relevant_passage_id"])
        order = np.argsort(-S[i])
        own = [j for j in order[:2000] if units[j].passage_id == pid]
        if not own:
            continue
        # Hard negative: a highly ranked chunk of another passage, skipping
        # the very top ranks, where a different passage may also answer.
        others = [j for j in order[:30] if units[j].passage_id != pid][3:]
        if not others:
            continue
        triples.append({"query": QUERY_PREFIX + r["question"], "positive": units[own[0]].text,
                        "negative": units[rng.choice(others)].text})
    rng.shuffle(triples)
    with TRIPLES.open("w") as f:
        for t in triples:
            f.write(json.dumps(t) + "\n")
    print(f"{len(triples)} triples from {len(rows)} questions -> {TRIPLES}")
    return 0


def export_onnx(model_dir: Path, out_dir: Path) -> None:
    """ONNX (last_hidden_state) + tokenizer + rag_model.json for LocalOnnxModel."""
    from optimum.onnxruntime import ORTModelForFeatureExtraction
    from transformers import AutoTokenizer

    out_dir.mkdir(parents=True, exist_ok=True)
    ORTModelForFeatureExtraction.from_pretrained(str(model_dir), export=True).save_pretrained(str(out_dir))
    AutoTokenizer.from_pretrained(str(model_dir)).save_pretrained(str(out_dir))
    (out_dir / "rag_model.json").write_text(json.dumps(
        {"base": BASE_HF, "query_prefix": QUERY_PREFIX, "pooling": "cls", "max_length": 512}, indent=2))
    print(f"exported ONNX model to {out_dir}")


def train(epochs: int, batch_size: int, lr: float, max_seq: int, name: str, mini_batch: int) -> int:
    import torch
    from datasets import Dataset
    from sentence_transformers import SentenceTransformer, SentenceTransformerTrainer, losses
    from sentence_transformers.training_args import BatchSamplers, SentenceTransformerTrainingArguments

    rows = [json.loads(line) for line in TRIPLES.read_text().splitlines()]
    data = Dataset.from_list(rows)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    model = SentenceTransformer(BASE_HF, device=device)
    model.max_seq_length = max_seq

    work = MODELS_DIR / f"{name}-st"
    args = SentenceTransformerTrainingArguments(
        output_dir=str(work / "checkpoints"),
        num_train_epochs=epochs,
        per_device_train_batch_size=batch_size,
        learning_rate=lr,
        warmup_ratio=0.1,
        fp16=device == "cuda",
        # In-batch negatives: no two examples of a batch share a passage text.
        batch_sampler=BatchSamplers.NO_DUPLICATES,
        save_strategy="no",
        logging_steps=20,
        report_to=[],
        seed=7,
    )
    # Cached MNRL (GradCache): the full batch's in-batch negatives in
    # mini-batches, so a 32-question batch fits in little GPU memory
    # (CUDA under WSL could allocate only ~1.5 GB here).
    loss = (losses.CachedMultipleNegativesRankingLoss(model, mini_batch_size=mini_batch) if mini_batch
            else losses.MultipleNegativesRankingLoss(model))
    SentenceTransformerTrainer(model=model, args=args, train_dataset=data, loss=loss).train()
    model.save(str(work))
    export_onnx(work, MODELS_DIR / name)
    # The untuned model through the same export path: checks LocalOnnxModel
    # against fastembed, so a gain is the fine-tuning and not the runtime.
    base = MODELS_DIR / "arctic-s-base"
    if not (base / "model.onnx").exists():
        export_onnx(_hf_snapshot(), base)
    return 0


def _hf_snapshot() -> Path:
    from huggingface_hub import snapshot_download

    return Path(snapshot_download(BASE_HF))


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prepare")
    p.add_argument("pairs", nargs="*", help="make_devset.py outputs (default: eval/.cache/train_pairs.*.json)")
    p.add_argument("--seed", type=int, default=7)
    t = sub.add_parser("train")
    t.add_argument("--epochs", type=int, default=2)
    t.add_argument("--batch-size", type=int, default=32)
    t.add_argument("--lr", type=float, default=2e-5)
    t.add_argument("--max-seq", type=int, default=256)
    t.add_argument("--name", default="arctic-s-ft")
    t.add_argument("--mini-batch", type=int, default=8,
                   help="GradCache mini-batch for CachedMultipleNegativesRankingLoss; 0 = plain MNRL")
    args = parser.parse_args(argv)
    if args.cmd == "prepare":
        files = args.pairs or sorted(str(p) for p in CACHE.glob("train_pairs.*.json"))
        return prepare(files, args.seed)
    return train(args.epochs, args.batch_size, args.lr, args.max_seq, args.name, args.mini_batch)


if __name__ == "__main__":
    sys.exit(main())
