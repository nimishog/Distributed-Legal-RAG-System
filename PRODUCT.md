# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users
Two audiences, weighted equally (confirmed 2026-12-19):
- Legal researchers (law students, practitioners) asking real questions about Victorian criminal law and checking the cited Charge Book passages.
- Engineers and recruiters evaluating the system: the distributed C++ vector search, serverless design, benchmarks and retrieval work.

## Product Purpose
Juris Core answers legal questions with numbered citations to passages of the Victorian Criminal Charge Book (Australia), retrieved by a sharded vector search across three C++ shard nodes. Success: a reader gets a correct, cited answer in seconds and can verify it against the source; an evaluator sees a working, measured distributed system.

## Positioning
Retrieval runs on its own C++ scatter-gather search over consistent-hash shards (AWS Lambda in production, scales to zero), with measured results: recall@5 0.72 on legal-rag-bench, 2,000 req/s sustained on AWS.

## Operating Context
- Chat UI streams progress stages (understanding, searching, reading, writing) and the answer; follow-ups use earlier turns; conversations are saved in the browser only.
- The backend scales to zero, so the first request can be slow while it wakes.
- Public demo limits: 6 new questions per hour and 15 per day per user, plus a daily/monthly LLM budget; cached answers are free.
- Out-of-scope questions get a general, uncited answer flagged "Outside the Charge Book".

## Capabilities and Constraints
- React 18 + Vite + Tailwind SPA, deployed on Vercel; two routes: landing (`/`) and chat (`/chat`).
- Dark theme is the default; a light theme is available and remembered.
- Research assistance only, not legal advice (must stay visible).

## Brand Commitments
- Name: Juris Core. Logo: a balance whose beam pivots on a blue node (2026-12-19); no tile or ring.
- Visual direction pinned by the owner (2026-12-19): inspired by Google AI Studio's welcome and apps pages, especially its font (Google Sans Flex) and colour scheme. Inspiration only: no Google logos, names or product marks.
- A new chat starts with the question box centred, as on AI Studio's start screen; the first question moves it to the bottom.
- Frozen chat bar, after AI Studio's idle prompt box (from the owner's screen recording, 2026-12-19): after 10 s idle, or 1 s while an answer is in flight, frost closes in and the box becomes a frozen lake with original winter scenes (kites, ice fishing, skaters, hockey). Characters stay inside the box; hover, focus or typing melts it.

## Evidence on Hand
- Benchmarks and load-test results in README.md, docs/BENCHMARKS.md, docs/RETRIEVAL_EXPERIMENTS.md.
- Screenshots in docs/images/.
- No testimonials or user counts exist; do not invent them.

## Product Principles
1. Every claim is checkable: answers cite passages, numbers come from committed measurements.
2. Honest states: say when an answer is general, cut short, slow, limited or offline.
3. Fast and calm under waiting: progress is real, motion is smooth and never blocks reading.

## Accessibility & Inclusion
Respect prefers-reduced-motion; keyboard focus visible; WCAG AA contrast for text in both themes.
