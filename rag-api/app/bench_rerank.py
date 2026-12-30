"""How fast is the rerank service on this machine? Real guide chunks, one question = 2 requests of 24 documents, as in /ask.
  docker compose exec rag-api python -m app.bench_rerank
Measured on an L4 in notebook 25b (p50): 1 question 1.1s, 8 at once 8.5s."""
import random
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor

from . import config, settings, store
from .models import Reranker

REFERENCE = {1: 1.1, 8: 8.5}
WORDS = "publish scenario schedule bot phone template regex menu agent transfer mail code recording workspace timeout retry".split()


def run(rr, docs, levels=(1, 4, 8), rounds=5, seed=1):
    rnd = random.Random(seed)

    def question(_):
        ds = rnd.sample(docs, min(24, len(docs)))
        qs = [" ".join(["How do I", *rnd.sample(WORDS, 4)]) for _ in range(2)]     # new texts: no help from the prefix cache
        t = time.perf_counter()
        with ThreadPoolExecutor(2) as two:
            list(two.map(lambda q: rr.score(q, ds), qs))
        return time.perf_counter() - t
    question(0)                                          # warm-up
    out = {}
    for n in levels:
        with ThreadPoolExecutor(n) as pool:
            times = [t for _ in range(rounds) for t in pool.map(question, range(n))]
        out[n] = (statistics.median(times), max(times))
    return out


def main():
    from transformers import AutoTokenizer
    c = config.load(settings.CONFIG_PATH)["models"]["rerank"]
    rr = Reranker(AutoTokenizer.from_pretrained(c["repo"], revision=c["revision"]))
    docs = [r["rerank_text"] for r in store.load_rows()[2]]
    print("questions at once | median | slowest | L4 in the notebook")
    slow = False
    for n, (med, top) in run(rr, docs).items():
        ref = REFERENCE.get(n)
        slow |= bool(ref and med > 1.5 * ref)
        print(f"{n:17} | {med:5.2f}s | {top:6.2f}s | {f'{ref}s' if ref else '-'}")
    print("slower than measured: something else is using the GPU, or it is not an L4" if slow else "ok")
    return int(slow)


if __name__ == "__main__":
    sys.exit(main())
