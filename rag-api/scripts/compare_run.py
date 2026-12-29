"""Runs the questions of a notebook run against a live rag-api and compares: decision, sources, actions.
  python scripts/compare_run.py runs/26_prod_final/answers26.csv --url http://127.0.0.1:8080 [--limit 50]
Expect a few differences on temperature-0 noise (±1–2 questions between notebook runs)."""
import argparse
import csv
import json
import statistics
import urllib.request

ap = argparse.ArgumentParser()
ap.add_argument("csv")
ap.add_argument("--url", default="http://127.0.0.1:8080")
ap.add_argument("--limit", type=int)
ap.add_argument("--out", default="compare_run.jsonl")
a = ap.parse_args()
csv.field_size_limit(10**7)
rows = list(csv.DictReader(open(a.csv, encoding="utf-8-sig")))[:a.limit]
split = lambda s: [x for x in (s or "").split(", ") if x]
n = {"type": 0, "top1": 0, "sources": 0, "actions": 0, "error": 0}
ms = []
with open(a.out, "w", encoding="utf-8") as out:
    for k, r in enumerate(rows, 1):
        req = urllib.request.Request(a.url + "/ask", json.dumps({"question": r["q"]}).encode(), {"Content-Type": "application/json"})
        try:
            x = json.load(urllib.request.urlopen(req, timeout=180))
        except Exception as e:
            n["error"] += 1
            print(f"{r['id']} {r['lang']}: {e}")
            continue
        want = split(r["sources"])
        same = {"type": x["type"] == r["type"], "top1": x["sources"][:1] == want[:1], "sources": set(x["sources"]) == set(want),
                "actions": {i["id"] for i in x["actions"]} == set(split(r["actions"]))}
        for f, ok in same.items():
            n[f] += ok
        ms.append(x["ms"])
        if not same["type"]:
            print(f"{r['id']} {r['lang']}: {r['type']} → {x['type']} | {r['q'][:70]}")
        out.write(json.dumps({"id": r["id"], "lang": r["lang"], "q": r["q"], "same": same, "notebook": {c: r[c] for c in ("type", "sources", "actions", "answer")},
                              "api": {c: x[c] for c in ("type", "sources", "answer")} | {"actions": [i["id"] for i in x["actions"]]}, "ms": x["ms"]}, ensure_ascii=False) + "\n")
        if k % 20 == 0:
            print(f"{k}/{len(rows)}", flush=True)
t = len(rows)
print(f"same decision {n['type']}/{t} · same first source {n['top1']}/{t} · same sources {n['sources']}/{t} · same actions {n['actions']}/{t} · "
      f"errors {n['error']} · median {statistics.median(ms) if ms else 0:.0f}ms → {a.out}")
