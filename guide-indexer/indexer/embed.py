"""bge-m3 dense embeddings, normalised — same call as notebook 11 (encode_docs)."""
from __future__ import annotations
import os

EMBED_REPO = os.environ.get("EMBED_REPO", "BAAI/bge-m3")
EMBED_REV = os.environ.get("EMBED_REV", "main")       # pin a commit in production
DIM = 1024


class BgeM3:
    def __init__(self, device: str | None = None, batch: int = 16):
        import torch
        from sentence_transformers import SentenceTransformer
        device = device or os.environ.get("EMBED_DEVICE") or ("cuda" if torch.cuda.is_available() else "cpu")
        kw = {"torch_dtype": torch.float16} if device == "cuda" else {}
        self.model = SentenceTransformer(EMBED_REPO, revision=EMBED_REV, device=device, model_kwargs=kw)
        self.batch = batch
        self.name = f"{EMBED_REPO}@{EMBED_REV}"

    def encode(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        v = self.model.encode(texts, batch_size=self.batch, normalize_embeddings=True, convert_to_numpy=True)
        return v.astype("float32").tolist()


def load_tokenizer():
    """The chunking tokenizer. Not the embedding model's: notebook 11 chunks with Qwen3-Embedding-0.6B."""
    from transformers import AutoTokenizer
    return AutoTokenizer.from_pretrained(
        os.environ.get("CHUNK_TOKENIZER", "Qwen/Qwen3-Embedding-0.6B"),
        revision=os.environ.get("CHUNK_TOKENIZER_REV", "97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3"))
