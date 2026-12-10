# Retrieval experiments (legal-rag-bench)

Goal: raise passage-level recall@5 on the 100 `isaacus/legal-rag-bench`
questions from the MiniLM baseline (0.33) towards 0.6.

**Outcome:** shipped `snowflake/snowflake-arctic-embed-s` with every chunk
prefixed by its section title: recall@5 0.33 → 0.42, recall@1 0.14 → 0.23,
MRR 0.23 → 0.32 (offline, exact search). The 0.6 target was not reached; see
[What was not tried](#what-was-not-tried).

## Confirmed on the local stack

After rebuilding the images and re-ingesting the full corpus (8,940 chunks,
17,880 rows with RF = 2), `make eval` through the gateway, router and HNSW
shards (`ef_search` 200) gave exactly the offline numbers:

| Run | R@1 | R@3 | R@5 | R@10 | MRR@10 | Not in top 30 chunks | `/api/search` p50 / p95 |
|---|---|---|---|---|---|---|---|
| Before: all-MiniLM-L6-v2 | 0.14 | 0.24 | 0.34 | 0.42 | 0.216 | 48/100 | — / 33 ms |
| After: arctic-embed-s + titles | 0.23 | 0.36 | 0.42 | 0.48 | 0.311 | 41/100 | 36 / 63 ms |

Raw output: `eval/results/retrieval-20261209T230241Z.json`. Search latency
roughly doubled (p95 33 → 63 ms, sequential client, one embedding thread per
gateway worker), as expected from a model twice as deep.

## Method

`eval/offline_eval.py` runs the whole retrieval pipeline in-process: it
builds retrieval units with the production chunker and
`rag_common.embedding.document_text`, embeds them, searches exactly, and
scores with the same functions as `eval/retrieval_eval.py`. Embeddings are
cached per model, so each experiment after the first takes seconds.

- **Parity:** with the production configuration it reproduces the stack's
  `make eval` result (offline 0.14 / 0.33 / 0.42 at recall@1/5/10, stack 0.14 /
  0.34 / 0.42). Production and harness build byte-identical document text,
  and the gateway's query vectors equal the harness's (max difference 0.0).
- **Noise:** 100 questions give a 95% interval of about ±0.09 on recall@5.
  Differences smaller than that are suggestive, not proven.
- **Selection bias:** `eval/cv_select.py` runs repeated 5-fold
  cross-validation over all configurations (pick the best on 80 questions,
  score it on the other 20) to estimate what "pick the best" really scores.
  It is conservative when several configurations are nearly tied.
- **No synthetic dev set:** generating one needs an OpenAI key
  (`eval/make_devset.py` is ready for when one is available).

## Results (100 test questions, exact search)

Units: `prod` = production chunks as stored; `title` = chunks cleaned and
prefixed with their section title (what now ships); `passage` = one vector
per whole passage. Hybrid = dense + BM25 fused with reciprocal rank fusion
(BM25 weight 0.5 unless noted).

| Model | Units | Retrieval | R@1 | R@5 | R@10 | R@50 | R@100 | MRR |
|---|---|---|---|---|---|---|---|---|
| all-MiniLM-L6-v2 (old) | prod | dense | 0.14 | 0.33 | 0.42 | 0.61 | 0.77 | 0.227 |
| all-MiniLM-L6-v2 | prod | BM25 only | 0.13 | 0.27 | 0.32 | 0.53 | 0.61 | 0.195 |
| all-MiniLM-L6-v2 | prod | hybrid (w 1.0) | 0.15 | 0.32 | 0.42 | 0.74 | 0.83 | 0.243 |
| bge-small-en-v1.5 | prod | dense | 0.18 | 0.29 | 0.36 | 0.56 | 0.68 | 0.238 |
| bge-small-en-v1.5, no query instruction | prod | dense | 0.11 | 0.22 | 0.32 | 0.53 | 0.61 | 0.174 |
| snowflake-arctic-embed-xs | prod | dense | 0.16 | 0.27 | 0.36 | 0.57 | 0.62 | 0.223 |
| jina-embeddings-v2-small-en | prod | dense | 0.12 | 0.26 | 0.32 | 0.58 | 0.65 | 0.192 |
| snowflake-arctic-embed-s | prod | dense | 0.17 | 0.41 | 0.46 | 0.67 | 0.77 | 0.285 |
| snowflake-arctic-embed-s | prod | hybrid | 0.20 | 0.40 | 0.48 | 0.71 | 0.79 | 0.288 |
| **snowflake-arctic-embed-s (shipped)** | **title** | **dense** | **0.23** | **0.42** | **0.48** | **0.72** | **0.78** | **0.322** |
| snowflake-arctic-embed-s | title | hybrid | 0.22 | 0.40 | 0.50 | 0.73 | 0.81 | 0.313 |
| snowflake-arctic-embed-s | passage | dense | 0.22 | 0.43 | 0.49 | 0.71 | 0.74 | 0.315 |
| snowflake-arctic-embed-s | passage | hybrid | 0.23 | 0.42 | 0.55 | 0.73 | 0.83 | 0.325 |
| snowflake-arctic-embed-s | passage+title+prod fused | dense | 0.24 | 0.46 | 0.53 | 0.72 | 0.79 | 0.342 |

Rerankers (re-scoring the top passages of a hybrid first stage):

| First stage | Reranker | R@5 before → after |
|---|---|---|
| MiniLM hybrid, top 50 | ms-marco-MiniLM-L-6-v2 | 0.32 → 0.18 |
| arctic-s hybrid (w 1.0), top 30 | jina-reranker-v1-turbo-en | 0.35 → 0.36 |

Cross-validated estimates over all configurations: recall@5 0.43 (the
three-view fusion was picked in 212 of 250 folds), recall@10 0.51.

## Findings

1. **The embedding model mattered most, and benchmark rankings did not
   predict it.** bge-small ranks above MiniLM on MTEB but scored lower here;
   arctic-s was the only small model that beat MiniLM.
2. **Titles on every chunk raise the right passage to the top.** Each passage
   starts with its `# <section title>` heading, so only its first chunk
   carried the title. Prefixing every chunk raised recall@1 from 0.17 to 0.23
   and MRR from 0.285 to 0.322 at little cost.
3. **BM25 adds depth, not precision.** Hybrid search lifts recall@100 to about
   0.83 but does not improve the top 5 on these questions.
4. **Small web-trained rerankers fail on scenario questions.** The questions
   are long fact patterns (median 46 words). The MS MARCO cross-encoder's
   scores flatten on them (all about −7), so reranking scrambled good results.
5. **Fusing several views of the corpus helps a little** (0.46), but stores
   three vector sets per shard. Not shipped.

## What shipped

- `rag_common/embedding.py`: default model `snowflake/snowflake-arctic-embed-s`
  (384-d, so no schema change); query instruction per model
  (`QUERY_PREFIXES`, applied by `embed_query`/`embed_queries`); 
  `document_text()` builds the embedded text (cleaned, title-prefixed).
- `data_ingestion/src/chunker.py`: each chunk gets `embed_text`; the stored
  and displayed `text` is unchanged and `embed_text` is not sent to shards.
- Gateway: the micro-batched path also applies the query instruction; the
  answer-cache key now includes the embedding model.

**Re-ingest after upgrading:** vectors from the old model are not comparable
with the new model's queries. Rebuild the corpus (`make ingest` locally, a new
`CorpusVersion` on Lambda) before serving.

**Cost:** arctic-s has 12 layers to MiniLM-L6's 6, so query embedding costs
roughly twice the compute; measured 13 ms median (24 ms p95) per question on 4
CPU threads.

Re-measured capacity on the local benchmark stack (2026-12-10, `510118c`,
`/api/search`, mock LLM, 12 stack threads; details in
[BENCHMARKS.md](BENCHMARKS.md)):

| Query embeddings | Model | Sustained | Steady p95 / p99 | recall@5 |
|---|---|---|---|---|
| CPU (ONNX) | all-MiniLM-L6-v2 (before, `657dcf3`) | 500 req/s | 38 / 58 ms | 0.34 |
| CPU (ONNX) | arctic-embed-s + titles | 250 req/s | 37 / 43 ms | 0.42 |
| GPU (RTX 4060 Laptop) | all-MiniLM-L6-v2 (before, `657dcf3`) | 1,000 req/s | 164 / 217 ms | 0.35 |
| GPU (RTX 4060 Laptop) | arctic-embed-s + titles | 500 req/s | 19 / 25 ms | 0.42 |

The highest passing step halved on both CPU and GPU. With steps of 250 /
500 / 1,000 req/s, the new limits lie between 250 and 500 (CPU) and between
500 and 1,000 (GPU). The failing steps saturated the 12 stack threads.
The two runs also differ in code (`657dcf3` → `510118c`), so the drop is not
attributed to the model alone.

## What was not tried

- **768-d models** (arctic-m, bge-base, nomic) and **bge-reranker-base**:
  their downloads repeatedly stalled on the network used for these runs.
- **LLM query rewriting / HyDE** and a **synthetic dev set**: need an OpenAI
  key.
- **Fine-tuning** the embedding model on synthetic question–passage pairs.

These are the remaining routes to 0.6.

## Reproduce

```bash
cd eval && uv venv --python 3.12 .venv && uv pip install --python .venv/bin/python \
    "fastembed==0.4.2" "numpy>=1.26,<3" rank_bm25 pyarrow openai pytest && cd ..
mkdir -p eval/.cache
curl -L -o eval/.cache/corpus.parquet \
  "https://huggingface.co/datasets/isaacus/legal-rag-bench/resolve/refs%2Fconvert%2Fparquet/corpus/test/0000.parquet"
curl -L -o eval/.cache/qa.parquet \
  "https://huggingface.co/datasets/isaacus/legal-rag-bench/resolve/refs%2Fconvert%2Fparquet/qa/test/0000.parquet"
eval/.venv/bin/python eval/offline_eval.py --model arctic-s --units title
eval/.venv/bin/python eval/cv_select.py eval/results/offline-*.json
```
