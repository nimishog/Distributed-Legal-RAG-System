"""Check that the fan-out router and the merged search function agree.

Usage: python3 scripts/compare_topologies.py <router-url> <search-url>
Both URLs are Runtime Interface Emulator endpoints (see docker-compose.local.yml).
"""
import json
import random
import sys
import time
import urllib.request

INVOKE = "/2015-03-31/functions/function/invocations"
DIM = 384


def invoke(base, payload, attempts=30):
    data = json.dumps(payload).encode()
    for i in range(attempts):  # emulators take a moment to load snapshots
        try:
            req = urllib.request.Request(base + INVOKE, data=data, method="POST")
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read())
        except OSError:
            if i == attempts - 1:
                raise
            time.sleep(1)


def main(router, search):
    for name, base in (("router", router), ("search", search)):
        health = invoke(base, {"op": "health"})
        shards = [(s["function"], s["healthy"], s["total_chunks"]) for s in health["shards"]]
        print(f"{name:6} health={health['healthy']} partial={health['partial']} shards={shards}")
        if not health["healthy"] or health["partial"]:
            sys.exit(f"{name} is not fully healthy")

    rng = random.Random(7)
    for i in range(20):
        query = [rng.uniform(-1, 1) for _ in range(DIM)]
        req = {"op": "search", "embedding": query, "top_k": 10}
        a, b = invoke(router, req), invoke(search, req)
        ids_a = [r["id"] for r in a["results"]]
        ids_b = [r["id"] for r in b["results"]]
        if ids_a != ids_b or a["partial"] != b["partial"]:
            sys.exit(f"query {i}: results differ\n router={ids_a}\n search={ids_b}")
    print("20/20 searches identical (top 10 ids and order)")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
