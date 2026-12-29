"""rag_api_config.json — the single source of models, thresholds, prompts and messages."""
import json

_NEED = ["models", "retrieval", "screen", "page_only", "clarify", "actions", "prompts", "messages", "json", "wizard", "regex_ai"]


def load(path):
    if not path.is_file():
        raise SystemExit(f"missing {path} — copy runs/26_prod_final/rag_api_config.json there")
    cfg = json.loads(path.read_text(encoding="utf-8"))
    miss = [k for k in _NEED if k not in cfg]
    if miss:
        raise SystemExit(f"{path}: missing {miss} — this must be the file of notebook 26, not an earlier one")
    if cfg["models"]["rerank"].get("service") != "rerank" or not cfg["models"]["rerank"].get("revision"):
        raise SystemExit(f"{path}: the reranker is not the vLLM service — this must be the file of notebook 26")
    if cfg["regex_ai"].get("service") != "llm" or not cfg["regex_ai"].get("guard"):
        raise SystemExit(f"{path}: regex_ai.service must be 'llm' (qwen-api was removed)")
    if cfg["clarify"].get("mode") != "rule":
        raise SystemExit("clarify.mode must be 'rule' (the 'score' mode was rejected in notebook 14)")
    if cfg["retrieval"].get("mode") not in ("dual_max", "base"):
        raise SystemExit(f"unknown retrieval.mode {cfg['retrieval'].get('mode')!r}")
    return cfg
