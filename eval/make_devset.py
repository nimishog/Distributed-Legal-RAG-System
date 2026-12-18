"""Generate a synthetic development set for retrieval tuning.

The benchmark has only 100 questions, too few to tune against without
overfitting. This script asks an LLM to write questions in the benchmark's
style (mostly fact-pattern scenarios) from randomly chosen corpus passages,
each labelled with the passage it came from. Passages that answer any of the
100 test questions are excluded, so the dev and test sets never share an
answer.

Check that the dev set is a fair proxy before trusting it: the baseline
(MiniLM, production chunks) should score roughly the same on dev as on test.

Usage (needs OPENAI_API_KEY in the environment or in .env; LLM_BASE_URL
selects an OpenAI-compatible provider, e.g. the Gemini API for Gemma):
  eval/.venv/bin/python eval/make_devset.py --n 300
  eval/.venv/bin/python eval/make_devset.py --n 300 --model gemma-4-26b-a4b-it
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


def env_setting(name: str) -> str:
    """From the environment, else from the repository's .env file."""
    value = os.environ.get(name, "")
    if not value:
        env = ROOT / ".env"
        if env.exists():
            for line in env.read_text().splitlines():
                if line.startswith(name + "="):
                    value = line.split("=", 1)[1].strip().strip('"').strip("'")
    return value


def load_api_key() -> str:
    key = env_setting("OPENAI_API_KEY")
    if not key or key.startswith("sk-your-"):
        raise SystemExit("OPENAI_API_KEY is not set (environment or .env)")
    return key


def llm_options(model: str) -> dict:
    """Extra chat-completion arguments. Gemma 4 thinks before answering by
    default (10-40 s per call, with a <thought> block in the reply);
    thinking_level "minimal" turns that off (~1 s), as in the gateway's
    provider_extra_body. Sent only to Gemma: other providers reject it."""
    if "gemma" in model.lower():
        # The Gemini endpoint reads a literal "extra_body" key in the JSON
        # body; the SDK's extra_body argument merges into the top level.
        return {"extra_body": {"extra_body": {"google": {"thinking_config": {"thinking_level": "minimal"}}}}}
    return {}


def strip_thought(content: str) -> str:
    """Drop a leading <thought>...</thought> block, if the model sent one."""
    content = content or ""
    end = content.find("</thought>")
    return content[end + len("</thought>"):].strip() if end != -1 else content.strip()


def parse_question(content: str) -> str:
    """The question from a JSON reply; tolerates code fences and extra prose
    (not every OpenAI-compatible model honours JSON mode)."""
    content = strip_thought(content)
    start, end = content.find("{"), content.rfind("}")
    if start == -1 or end <= start:
        return ""
    try:
        return str(json.loads(content[start:end + 1]).get("question", "")).strip()
    except json.JSONDecodeError:
        return ""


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


async def generate(n: int, seed: int, model: str, concurrency: int,
                   base_url: str = "", exclude_ids: Sequence[str] = ()) -> List[dict]:
    from openai import AsyncOpenAI

    client = AsyncOpenAI(api_key=load_api_key(), base_url=base_url or None, max_retries=6, timeout=120)
    docs = load_corpus()
    test_answers = {q["relevant"] for q in load_queries("test")} | set(exclude_ids)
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
                    **llm_options(model),
                )
                question = parse_question(resp.choices[0].message.content)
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
    parser.add_argument("--base-url", default=env_setting("LLM_BASE_URL"),
                        help="OpenAI-compatible endpoint (default: LLM_BASE_URL; empty = OpenAI)")
    parser.add_argument("--exclude", default="",
                        help="JSON file of earlier rows whose passages to skip (e.g. the dev set, "
                             "when generating fine-tuning data)")
    args = parser.parse_args(argv)

    exclude = []
    if args.exclude:
        exclude = [r["relevant_passage_id"] for r in json.loads(Path(args.exclude).read_text())]
    rows = asyncio.run(generate(args.n, args.seed, args.model, args.concurrency, args.base_url, exclude))
    Path(args.out).write_text(json.dumps(rows, indent=2))
    print(f"wrote {len(rows)} questions to {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
