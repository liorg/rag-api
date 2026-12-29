"""Environment only. Models, thresholds and prompts come from config/rag_api_config.json."""
import os
from pathlib import Path


def _s(name, default=None):
    v = os.environ.get(name)
    return v if v not in (None, "") else default


DATABASE_URL = _s("DATABASE_URL")
CONFIG_PATH = Path(_s("CONFIG_PATH", str(Path(__file__).resolve().parent.parent / "config" / "rag_api_config.json")))
WIZARD_TEXTS = Path(_s("WIZARD_TEXTS", str(CONFIG_PATH.parent / "guide-wizard.json")))
DATA_DIR = Path(_s("DATA_DIR", "/data/rag-api"))

LLM_URL = _s("LLM_URL", "http://llm:8000").rstrip("/")
LLM_MODEL = _s("LLM_MODEL", "gemma")
RERANK_URL = _s("RERANK_URL", "http://rerank:8000").rstrip("/")
RERANK_TIMEOUT = float(_s("RERANK_TIMEOUT", "120"))
LLM_TIMEOUT = float(_s("LLM_TIMEOUT", "120"))

GUIDE_RAW = _s("GUIDE_RAW", "https://raw.githubusercontent.com/liorg/scenariobot-guide").rstrip("/")
GUIDE_DIR = _s("GUIDE_DIR")                # a local checkout instead of GitHub (development)
I18N_BASE = _s("I18N_BASE", "https://api.grossman.bot/api").rstrip("/")

REFRESH_SECONDS = int(_s("REFRESH_SECONDS", "60"))   # looks for a new indexer run
TERMS_TTL = int(_s("TERMS_TTL", "3600"))
VERSION = _s("BUILD_TAG", "1.0.0")
