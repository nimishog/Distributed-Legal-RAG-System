"""Generate a synthetic development set for retrieval tuning.

The benchmark has only 100 questions, too few to tune against without
overfitting. This script asks an LLM to write questions in the benchmark's
style (mostly fact-pattern scenarios) from randomly chosen corpus passages,
each labelled with the passage it came from. Passages that answer any of the
100 test questions are excluded, so the dev and test sets never share an
answer.

Check that the dev set is a fair proxy before trusting it: the baseline
(MiniLM, production chunks) should score roughly the same on dev as on test.

Usage (needs OPENAI_API_KEY in the environment or in .env):
  eval/.venv/bin/python eval/make_devset.py --n 300
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import sys
from pathlib import Path
from typing import List, Optional, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))
from offline_eval import CACHE, ROOT, clean_text, load_corpus, load_queries  # noqa: E402

STYLES = [
    # (weight, instruction)
    (0.7, "Write a realistic fact pattern (40-100 words) about named, fictional people in a Victorian "
          "criminal trial or investigation, ending with one question that this passage answers. The facts "
          "should make the reader work out which legal rule applies; do not name the rule if the passage "
          "is about identifying it."),
    (0.2, "Write one direct question (10-30 words) that a law student might ask and that this passage answers."),
    (0.1, "Write one short question (4-12 words) that this passage answers."),
]

PROMPT = """You write evaluation questions for a legal search engine over the Victorian (Australia) Criminal Charge Book.

Passage (section: {title}):
\"\"\"
{text}
\"\"\"

Task: {style}

Rules:
- The question must be answerable from this passage alone.
- Paraphrase: do not copy distinctive phrases, section numbers, or case names from the passage.
- Do not mention "the passage", "the text" or "the Charge Book".

Reply with JSON: {{"question": "..."}}"""


def load_api_key() -> str:
    key = os.environ.get("OPENAI_API_KEY", "")
    if not key:
        env = ROOT / ".env"
        if env.exists():
            for line in env.read_text().splitlines():
                if line.startswith("OPENAI_API_KEY="):
                    key = line.split("=", 1)[1].strip().strip('"').strip("'")
    if not key or key.startswith("sk-your-"):
        raise SystemExit("OPENAI_API_KEY is not set (environment or .env)")
    return key


def pick_style(rng: random.Random) -> str:
    r, acc = rng.random(), 0.0
    for weight, style in STYLES:
        acc += weight
        if r <= acc:
            return style
    return STYLES[-1][1]


def choose_passages(docs: Sequence[dict], exclude: set, n: int, seed: int, min_words: int = 60) -> List[dict]:
    pool = [d for d in docs if d["metadata"]["id"] not in exclude and len(d["text"].split()) >= min_words]
    rng = random.Random(seed)
    return rng.sample(pool, min(n, len(pool)))


async def generate(n: int, seed: int, model: str, concurrency: int) -> List[dict]:
    from openai import AsyncOpenAI

    client = AsyncOpenAI(api_key=load_api_key(), max_retries=3, timeout=60)
    docs = load_corpus()
    test_answers = {q["relevant"] for q in load_queries("test")}
    passages = choose_passages(docs, test_answers, n, seed)
    rng = random.Random(seed + 1)
    styles = [pick_style(rng) for _ in passages]
    sem = asyncio.Semaphore(concurrency)

    async def one(i: int, doc: dict) -> Optional[dict]:
        prompt = PROMPT.format(title=doc["metadata"]["title"], text=clean_text(doc["text"]), style=styles[i])
        async with sem:
            try:
                resp = await client.chat.completions.create(
                    model=model,
                    messages=[{"role": "user", "content": prompt}],
                    temperature=0.7,
                    response_format={"type": "json_object"},
                )
                question = json.loads(resp.choices[0].message.content or "{}").get("question", "").strip()
            except Exception as e:  # skip, do not abort the whole set
                print(f"  passage {doc['metadata']['id']}: {e}", file=sys.stderr)
                return None
        if not question:
            return None
        return {"id": f"dev-{i + 1:04d}", "question": question, "relevant_passage_id": doc["metadata"]["id"]}

    rows = await asyncio.gather(*(one(i, d) for i, d in enumerate(passages)))
    await client.close()
    return [r for r in rows if r]


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--n", type=int, default=300)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--model", default="gpt-4o-mini")
    parser.add_argument("--concurrency", type=int, default=8)
    parser.add_argument("--out", default=str(CACHE / "devset.json"))
    args = parser.parse_args(argv)

    rows = asyncio.run(generate(args.n, args.seed, args.model, args.concurrency))
    Path(args.out).write_text(json.dumps(rows, indent=2))
    print(f"wrote {len(rows)} questions to {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
