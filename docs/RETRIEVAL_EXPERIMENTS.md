# Retrieval experiments (legal-rag-bench)

Goal: raise passage-level recall@5 on the 100 `isaacus/legal-rag-bench`
questions from the MiniLM baseline (0.33) towards 0.6.

**Outcome:** recall@5 **0.33 → 0.72** in two rounds, past the 0.6 target.

| Round | What shipped | recall@5 | recall@10 |
|---|---|---|---|
| Baseline | all-MiniLM-L6-v2 | 0.33 | 0.42 |
| 1 (2026-12-09) | snowflake-arctic-embed-s, title-prefixed chunks | 0.42 | 0.48 |
| 2a (2026-12-18) | + HyDE query expansion in `/api/ask` | 0.63 | 0.71 |
| **2b (2026-12-19)** | **+ arctic-embed-s fine-tuned on LLM-written questions** | **0.72** | **0.79** |

All on the 100 test questions. Round 2 choices were made on a separate
276-question dev set and the test set was scored once per finalist. Prod
confirms the fine-tuned model alone (`/api/search` has no HyDE): recall@5
0.57, recall@10 0.64, the same as offline. See [Round 2](#round-2-dev-set-768-d-models-hyde-fine-tuning).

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

## Round 1 results (100 test questions, exact search)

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

## What shipped (round 1, 2026-12-09)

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

## Round 2: dev set, 768-d models, HyDE, fine-tuning

Unblocked by a Gemini API key (Gemma 4 26B for generation, thinking off).

**Dev set.** `eval/make_devset.py` had Gemma write 276 questions in the
benchmark's style (70 % fact-pattern scenarios) for random passages that
answer no test question. With ±0.05 at 95 % (vs ±0.09 on the 100 test
questions) it is the tuning set; the test set is scored once per finalist.

**768-d models** (`--units title`, dense):

| Model | Test R@5 | Dev R@5 | Pooled (376) | Dev R@100 |
|---|---|---|---|---|
| arctic-embed-s (384-d, shipped) | **0.42** | 0.34 | 0.36 | 0.78 |
| arctic-embed-m | 0.38 | **0.41** | **0.40** | **0.83** |
| bge-base-en-v1.5 | 0.33 | 0.38 | 0.37 | 0.82 |
| nomic-embed-text-v1.5 | 0.32 | — | — | — |

arctic-m leads on dev but not on test. With HyDE (below) the two tie when
pooled (~0.49–0.50), at ~3× the embedding cost, so the 384-d model stays.

**Query rewriting** (`eval/rewrite_queries.py`, `offline_eval.py --rewrite`).
Two rewrites by Gemma: `issue` (a short query naming the legal issue) and
`hyde` (a hypothetical Charge Book passage that would answer the question),
each used alone (`replace`), appended to the question (`concat`) or fused by
RRF (`fuse`). Dev R@5, title units:

| Model | none | issue/replace | issue/concat | hyde/replace | **hyde/concat** | hyde/fuse |
|---|---|---|---|---|---|---|
| arctic-s | 0.34 | 0.30 | 0.39 | 0.35 | **0.44** | 0.37 |
| arctic-m | 0.41 | 0.34 | 0.47 | 0.29 | **0.49** | 0.37 |

On test, arctic-s + hyde/concat scored **R@5 0.63, R@10 0.71, R@100 0.94**
(from 0.42 / 0.48 / 0.78). Replacing the question with the rewrite hurts;
appending it helps: the scenario's facts still matter, the passage supplies
the vocabulary of the rule. Shipped in `/api/ask` as `QUERY_EXPANSION=hyde`
(the same prompt; one extra short LLM call; on failure the plain question is
searched).

**Fine-tuning** (`eval/finetune.py`). Gemma wrote 1,365 more questions for
passages outside the dev and test sets (the script refuses any overlap). For
each, the positive is the passage's best-ranked chunk under the base model
and the hard negative a chunk of another passage ranked 4–30. arctic-embed-s
was trained for 2 epochs with cached MultipleNegativesRankingLoss (batch 32
in mini-batches of 8: CUDA under WSL could allocate only ~1.5 GB) in 40 s on
an RTX 4060, then exported to ONNX. The untuned model through the same export
and loader reproduces fastembed's scores exactly, so the gain is the training.

| Test set | R@1 | R@5 | R@10 | R@100 | MRR |
|---|---|---|---|---|---|
| base | 0.23 | 0.42 | 0.48 | 0.78 | 0.322 |
| base + HyDE | 0.29 | 0.63 | 0.71 | 0.94 | 0.419 |
| fine-tuned | **0.34** | 0.57 | 0.64 | 0.90 | 0.447 |
| **fine-tuned + HyDE** | 0.32 | **0.72** | **0.79** | **0.96** | **0.481** |

On dev the fine-tuned model scores 0.51 (0.52 with HyDE), but dev questions
come from the same generator as the training data, so the test numbers are
the honest ones. The model is still 384-d and the same size, so latency and
the load-test results are unchanged.

**Shipping.** `rag_common.embedding.LocalOnnxModel` loads the exported model
(fastembed 0.4 cannot load custom models). `EMBEDDING_MODEL=local:arctic-s-ft-v1`
names it everywhere; the files live in `s3://<corpus bucket>/models/`, the
deploy workflow bakes them into the gateway image, and `ingest.yml
-f embedding_model=local:arctic-s-ft-v1` re-embeds the corpus and switches
`CorpusVersion` and `EmbeddingModel` in one stack update.

**LLM context.** The answer model now gets the top 6 passages (R@6 = 0.73
with fine-tuned + HyDE), down from 10 (R@10 = 0.79), halving prompt tokens
against the provider's per-minute token quota.

## What was not tried

- **Rerankers** beyond the two small ones above (e.g. bge-reranker-v2, or
  the LLM ranking the top 20): left out by choice, as they add a model call
  per question.
- **More fine-tuning data** (questions for all ~4,900 passages, not ~1,400),
  and **fine-tuning arctic-embed-m**.
- **HyDE in `/api/search`**: kept out so retrieval stays one embedding plus
  one search (the 2,000 req/s load test measures that path).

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
