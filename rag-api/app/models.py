"""bge-m3 (fp16) in this process, and the client of the `rerank` service (Qwen3-Reranker-4B, FP8 in vLLM).
The score is the one the thresholds were measured with: sigmoid(yes − no) on exactly these token ids."""
import logging
import threading

import httpx
import numpy as np

from . import settings
from .llm import LLMError

log = logging.getLogger("rag.models")
RR_TASK = "Given a web search query, retrieve relevant passages that answer the query"
RR_PREFIX = ('<|im_start|>system\nJudge whether the Document meets the requirements based on the Query and the Instruct provided. '
             'Note that the answer can only be "yes" or "no".<|im_end|>\n<|im_start|>user\n')
RR_SUFFIX = "<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n"
RR_MAX_LENGTH = 2048
RR_BATCH = 48                                            # documents per request, as measured


class RerankError(LLMError):
    """The rerank service is down, timed out, or refused the request."""


class Reranker:
    def __init__(self, tok, url=None):
        self.tok = tok                                   # the tokenizer only, no weights
        self.http = httpx.Client(base_url=url or settings.RERANK_URL, timeout=httpx.Timeout(settings.RERANK_TIMEOUT, connect=5))
        self.pre, self.suf = (tok.encode(t, add_special_tokens=False) for t in (RR_PREFIX, RR_SUFFIX))
        self.budget = RR_MAX_LENGTH - len(self.pre) - len(self.suf)

    def score(self, q, docs):
        return [s for o in range(0, len(docs), RR_BATCH) for s in self._score(q, docs[o:o + RR_BATCH])]

    def _score(self, q, docs):
        """Token ids, not text: vLLM must not build its own prompt."""
        bodies = self.tok([f"<Instruct>: {RR_TASK}\n<Query>: {q}\n<Document>: {d}" for d in docs],
                          add_special_tokens=False, truncation=False)["input_ids"]
        over = sum(len(b) > self.budget for b in bodies)
        if over:                                         # only a very long question: the document's tail is cut
            log.warning("rerank: %d of %d inputs cut to %d tokens", over, len(bodies), self.budget)
        try:
            r = self.http.post("/classify", json={"model": "rerank", "input": [self.pre + b[:self.budget] + self.suf for b in bodies]})
        except httpx.HTTPError as e:
            raise RerankError(f"rerank: {type(e).__name__}") from e
        if r.status_code != 200:
            raise RerankError(f"rerank: HTTP {r.status_code} {r.text[:300]}")
        data = sorted(r.json()["data"], key=lambda x: x.get("index", 0))
        if len(data) != len(docs):
            raise RerankError(f"rerank: {len(data)} scores for {len(docs)} documents")
        return [float(x["probs"][-1] if isinstance(x["probs"], list) else x["probs"]) for x in data]

    def healthy(self):
        try:
            return self.http.get("/health", timeout=3).status_code == 200
        except httpx.HTTPError:
            return False


class Models:
    def __init__(self, cfg, embed_model):
        """embed_model = 'BAAI/bge-m3@<rev>' as written by the indexer: queries use exactly the model of the chunks."""
        import torch
        from sentence_transformers import SentenceTransformer
        from transformers import AutoTokenizer
        repo, _, rev = embed_model.partition("@")
        want = cfg["models"]["embed"]["repo"]
        if repo != want:
            raise RuntimeError(f"the chunks were embedded with {repo}, the config says {want} — re-run the indexer")
        if not torch.cuda.is_available():
            raise RuntimeError("no GPU")
        rr = cfg["models"]["rerank"]
        self.rerank = Reranker(AutoTokenizer.from_pretrained(rr["repo"], revision=rr["revision"]))
        good, bad = self.rerank.score("How do I publish a scenario?", ["To publish a scenario, press Publish.", "Bananas are yellow."])
        if not good > bad:                               # wrong --hf-overrides give scores that look fine and mean nothing
            raise RuntimeError(f"the rerank service scores a match {good:.3f} and a non-match {bad:.3f} — check its --hf-overrides")
        self.lock = threading.Lock()                     # one embedding at a time
        self.emb = SentenceTransformer(repo, revision=rev or None, device="cuda",
                                       model_kwargs={"torch_dtype": torch.float16}).eval()
        log.info("models ready: %s (%.1fGB on the GPU), rerank at %s", embed_model, torch.cuda.memory_allocated() / 2**30, settings.RERANK_URL)

    def embed(self, text):
        with self.lock:
            v = self.emb.encode(text, normalize_embeddings=True, convert_to_numpy=True, show_progress_bar=False)
        v = np.asarray(v, dtype=np.float32)
        return v / np.linalg.norm(v)

    def score(self, q, docs):
        return self.rerank.score(q, docs)

    def count_tokens(self, t):
        return len(self.rerank.tok.encode(t, add_special_tokens=False))

    def healthy(self):
        return self.rerank.healthy()
