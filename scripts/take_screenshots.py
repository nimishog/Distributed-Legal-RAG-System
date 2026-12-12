"""Capture the documentation screenshots from a running local stack.

Needs the local stack up (`make up`, full corpus ingested) and Playwright:
  uv pip install --python eval/.venv/bin/python playwright
  eval/.venv/bin/python -m playwright install chromium   # or set PLAYWRIGHT_CHROMIUM

Grafana panels show rates, so send some traffic first, e.g.
  python3 eval/retrieval_eval.py --base-url http://localhost:8000

Usage:
  eval/.venv/bin/python scripts/take_screenshots.py [--out docs/images]
      [--question "..."] [--theme dark|light]

Asking the question calls the configured LLM (LLM_MODE=openai costs a
fraction of a cent; with LLM_MODE=mock the answer is a placeholder).
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

FRONTEND = os.getenv("FRONTEND_URL", "http://localhost:5173")
GRAFANA = os.getenv("GRAFANA_URL", "http://localhost:3000")
DASHBOARD_UID = "legal-rag-overview"
VIEWPORT = {"width": 1280, "height": 860}
DEFAULT_QUESTION = "What must the prosecution prove for the offence of theft?"


def launch(p):
    exe = os.getenv("PLAYWRIGHT_CHROMIUM")
    return p.chromium.launch(executable_path=exe) if exe else p.chromium.launch()


def landing(browser, out: Path, theme: str) -> None:
    page = browser.new_page(viewport=VIEWPORT, color_scheme=theme)
    page.goto(FRONTEND, wait_until="networkidle")
    # Let the typewriter headline finish before capturing.
    page.wait_for_function("() => /Legal research\\b/.test(document.querySelector('h1')?.innerText || '')",
                           timeout=15000)
    page.wait_for_timeout(1500)
    page.screenshot(path=out / "landing.png")
    page.close()


def chat(browser, out: Path, question: str, theme: str) -> None:
    page = browser.new_page(viewport={"width": VIEWPORT["width"], "height": 1000}, color_scheme=theme)
    page.goto(f"{FRONTEND}/chat", wait_until="networkidle")
    page.get_by_label("Legal question input").fill(question)
    page.get_by_label("Send question").click()
    answer = page.locator('[data-testid="assistant-message"]').last
    answer.wait_for(timeout=20000)
    page.wait_for_function(
        "() => { const m = [...document.querySelectorAll('[data-testid=\"assistant-message\"]')].pop();"
        " return m && m.getAttribute('aria-busy') === 'false'; }",
        timeout=90000,
    )
    # 1) The answer with its citation markers, scrolled to its start.
    answer.evaluate("el => el.scrollIntoView({block: 'start'})")
    page.wait_for_timeout(800)
    page.screenshot(path=out / "chat-answer.png")
    # 2) The retrieved sources, expanded.
    sources = answer.get_by_role("button", name="Sources")
    if sources.count():
        sources.first.click()
        sources.first.evaluate("el => el.scrollIntoView({block: 'start'})")
        page.wait_for_timeout(800)
        page.screenshot(path=out / "chat-sources.png")
    page.close()


def grafana(browser, out: Path, theme: str) -> None:
    context = browser.new_context(viewport={"width": 1600, "height": 1000})
    page = context.new_page()
    # Grafana ignores HTTP basic auth for page views; log in through the form.
    page.goto(f"{GRAFANA}/login", wait_until="networkidle")
    page.locator('input[name="user"]').fill(os.getenv("GRAFANA_USER", "admin"))
    page.locator('input[name="password"]').fill(os.getenv("GRAFANA_PASSWORD", "admin"))
    page.locator('button[type="submit"]').click()
    # With the default password Grafana asks for a new one; skip it (the
    # password is left unchanged).
    skip = page.get_by_role("button", name="Skip")
    try:
        skip.wait_for(timeout=5000)
        skip.click()
    except Exception:
        pass
    page.wait_for_url(lambda url: "/login" not in url, timeout=15000)
    page.goto(f"{GRAFANA}/d/{DASHBOARD_UID}?orgId=1&from=now-{os.getenv('GRAFANA_WINDOW', '5m')}&to=now&kiosk&theme={theme}",
              wait_until="networkidle")
    page.wait_for_timeout(4000)  # panels query Prometheus after load
    page.screenshot(path=out / "grafana-dashboard.png")
    context.close()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", default="docs/images")
    parser.add_argument("--question", default=DEFAULT_QUESTION)
    parser.add_argument("--theme", default="dark", choices=["dark", "light"])
    parser.add_argument("--only", choices=["landing", "chat", "grafana"])
    args = parser.parse_args(argv)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = launch(p)
        try:
            if args.only in (None, "landing"):
                landing(browser, out, args.theme)
            if args.only in (None, "chat"):
                chat(browser, out, args.question, args.theme)
            if args.only in (None, "grafana"):
                grafana(browser, out, args.theme)
        finally:
            browser.close()
    for f in sorted(out.glob("*.png")):
        print(f"{f}  {f.stat().st_size // 1024} KB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
