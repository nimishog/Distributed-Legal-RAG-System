"""Rewrite benchmark questions with an LLM before retrieval, and cache them.

The questions are long fact patterns (median ~46 words) full of names and
distractor facts, so their embeddings mix the legal issue with noise. Two
rewrites are tried:

  issue  a short search query naming the legal issue(s) the facts raise
  hyde   a hypothetical Charge Book passage that would answer the question
         (HyDE: embed something shaped like a document, not a question)

offline_eval.py --rewrite <mode> reads the cache written here.

Usage (OPENAI_API_KEY / LLM_BASE_URL from the environment or .env):
  eval/.venv/bin/python eval/rewrite_queries.py --queries dev --mode issue
  eval/.venv/bin/python eval/rewrite_queries.py --queries test --mode hyde
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Dict, Optional, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))
from make_devset import env_setting, llm_options, load_api_key, strip_thought  # noqa: E402
from offline_eval import CACHE, load_queries  # noqa: E402

PROMPTS = {
    "issue": """You are helping search the Victorian (Australia) Criminal Charge Book, a guide for judges on criminal offences, defences, evidence and jury directions.

Question:
\"\"\"{question}\"\"\"

Identify the legal issue(s) a judge would look up to answer it. Ignore names and facts that do not change which rule applies.

Reply with only a search query of 10-30 words naming the offence, defence, element, doctrine or jury direction involved. No explanation.""",
    "hyde": """You are an expert on the Victorian (Australia) Criminal Charge Book, a guide for judges on criminal offences, defences, evidence and jury directions.

Question:
\"\"\"{question}\"\"\"

Write the passage of the Charge Book (60-120 words) that would answer this question, in its neutral, explanatory style: state the governing rule, its elements or conditions, and how it applies. Do not mention the people in the question. Reply with only the passage.""",
}


def cache_path(queries: str, mode: str, model: str) -> Path:
    return CACHE / f"rewrites-{queries}-{mode}-{model.replace('/', '_')}.json"


def load_rewrites(queries: str, mode: str, model: str) -> Dict[str, str]:
    path = cache_path(queries, mode, model)
    if not path.exists():
        raise SystemExit(f"{path} missing; run eval/rewrite_queries.py --queries {queries} --mode {mode}")
    return json.loads(path.read_text())


async def rewrite_all(rows: Sequence[dict], mode: str, model: str, concurrency: int,
                      done: Dict[str, str]) -> Dict[str, str]:
    from openai import AsyncOpenAI

    client = AsyncOpenAI(api_key=load_api_key(), base_url=env_setting("LLM_BASE_URL") or None,
                         max_retries=6, timeout=120)
    sem = asyncio.Semaphore(concurrency)
    out = dict(done)

    async def one(row: dict) -> None:
        qid = str(row["id"])  # JSON keys are strings; test ids are ints
        if qid in out:
            return
        async with sem:
            try:
                resp = await client.chat.completions.create(
                    model=model,
                    messages=[{"role": "user", "content": PROMPTS[mode].format(question=row["question"])}],
                    temperature=0.0,
                    **llm_options(model),
                )
                text = strip_thought(resp.choices[0].message.content).strip('"')
            except Exception as e:  # left out; a re-run fills the gap
                print(f"  {row['id']}: {e}", file=sys.stderr)
                return
        if text:
            out[qid] = text

    await asyncio.gather(*(one(r) for r in rows))
    await client.close()
    return out


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--queries", default="dev", choices=["test", "dev"])
    parser.add_argument("--mode", required=True, choices=sorted(PROMPTS))
    parser.add_argument("--model", default=env_setting("OPENAI_MODEL") or "gpt-4o-mini")
    parser.add_argument("--concurrency", type=int, default=6)
    args = parser.parse_args(argv)

    rows = load_queries(args.queries)
    path = cache_path(args.queries, args.mode, args.model)
    done = json.loads(path.read_text()) if path.exists() else {}
    out = asyncio.run(rewrite_all(rows, args.mode, args.model, args.concurrency, done))
    path.write_text(json.dumps(out, indent=2))
    missing = len(rows) - len(out)
    print(f"{len(out)}/{len(rows)} rewrites in {path}" + (f" ({missing} missing: re-run)" if missing else ""))
    return 0 if not missing else 1


if __name__ == "__main__":
    sys.exit(main())
