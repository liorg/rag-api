"""Product terms, wizard texts and the Regex AI guard words from /i18n/bundle/{lang}. The last good copy is kept on disk."""
import json
import logging
import re
import time

import httpx

from . import settings
from .text import LANG_NAMES

log = logging.getLogger("rag.terms")
REGEX_WORDS = {"space": "regexWordSpace", "or": "regexWordOr"}      # features/regex-ai.json, namespace regex
HE_PREFIX = r"(?:|ו|ה|ב|ל|מ|ש|כ|וה|וב|ול|ומ|וש|וכ|שה|שב|של|שמ|כש|מה|לכ|וכש|ושה|ושב|ושל)"
HE_SUFFIX = r"(?:|ים|ות|י|ה|ו|יה|יו|ית)"


def forms(v):
    return [x.strip() for x in v.split("/") if x.strip()]


def in_text(term, text, L):
    t = term.strip()
    if not t:
        return False
    if L == "he":
        rx = (r"(?<![א-ת])" + HE_PREFIX + r"\s+ה?".join(re.escape(w) for w in t.split()) + HE_SUFFIX + r"(?![א-ת])")
        return re.search(rx, text) is not None
    stem = " ".join(w[:-2] if len(w) > 5 else w for w in t.casefold().split())
    return stem in text.casefold()


class Terms:
    def __init__(self, cfg):
        t = cfg.get("terms") or {}
        self.rx = re.compile(t.get("key_regex", "^term[A-Z]"))
        self.langs = t.get("langs", ["he", "ar", "ru"])
        self.file = settings.DATA_DIR / "i18n.json"
        self.wizard = json.loads(settings.WIZARD_TEXTS.read_text(encoding="utf-8"))
        self.terms, self.ui, self.loaded_at, self.source = {}, {}, 0.0, None
        self.regex_words = {k: [] for k in REGEX_WORDS}

    def refresh(self):
        """→ True when the terms changed. The API is down: keep what is in memory, else the copy on disk."""
        try:
            b = {}
            for L in ["en", *self.langs]:
                r = httpx.get(f"{settings.I18N_BASE}/i18n/bundle/{L}", timeout=20)
                r.raise_for_status()
                b[L] = {k: v for k, v in r.json()["strings"].items()
                        if isinstance(v, str) and (self.rx.match(k) or k.startswith("guideWiz") or k in REGEX_WORDS.values())}
            source = "api"
            self.file.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.file.with_suffix(".tmp")
            tmp.write_text(json.dumps(b, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self.file)
        except (httpx.HTTPError, KeyError, ValueError, OSError) as e:
            log.warning("i18n: %s", str(e)[:200])
            self.loaded_at = time.time()
            if self.source:
                return False
            if not self.file.is_file():
                raise RuntimeError(f"no product terms: {settings.I18N_BASE} is unreachable and there is no {self.file}") from e
            b, source = json.loads(self.file.read_text(encoding="utf-8")), "disk"
        en = b["en"]
        new = {L: {en[k]: b[L][k] for k in en if self.rx.match(k) and k in b[L]
                   and b[L][k].strip().casefold() != en[k].strip().casefold()} for L in self.langs}
        self.regex_words = {k: [w for s in b.values() for w in forms(s.get(key) or "")] for k, key in REGEX_WORDS.items()}
        miss = [REGEX_WORDS[k] for k, w in self.regex_words.items() if not w]
        if miss:
            log.warning("i18n has no %s — upload features/regex-ai.json. Until then the Regex AI guard is partial", ", ".join(miss))
        changed = new != self.terms
        self.terms, self.ui = new, b
        self.loaded_at, self.source = time.time(), source
        return changed

    def text(self, key, lang):
        """Wizard text: the DB in the user's language, else the features file, else English."""
        w = self.wizard.get(key) or {}
        return ((self.ui.get(lang) or {}).get(key) or w.get(lang) or (self.ui.get("en") or {}).get(key) or w.get("en") or key)

    def translate_system(self, q, L):
        T = self.terms.get(L) or {}
        voc = ", ".join(f"{'/'.join(forms(tr))}={en}" for en, tr in T.items())
        s = (f"You translate {LANG_NAMES.get(L, L)} user questions about the ScenarioBot product (a WhatsApp conversation testing platform) into natural English.\n"
             "Keep product names, UI labels, button names, API paths, status values, codes and any English words exactly as written "
             "(for example Playback, firing, Pending, TWO_FACTOR_REQUIRED, API Explorer, Cloud API).\n"
             + (f"Product vocabulary (user's word = English term): {voc}.\n" if voc else "")
             + "Output only the English question, on one line, with no quotes and no explanation.")
        h = [(f, en) for en, tr in T.items() for f in forms(tr) if in_text(f, q, L)]
        h = [(f, en) for f, en in h if not any(f != g and f in g for g, _ in h)]
        if h:
            s += "\nProduct terms in this question — translate them exactly as: " + "; ".join(f"{a} = {b}" for a, b in h) + "."
        return s

    def answer_terms(self, L, texts):
        T = self.terms.get(L)
        if not T:
            return ""
        blob = " ".join(texts).casefold()
        hits = [(en, tr) for en, tr in T.items()
                if re.search(r"(?<![a-z])" + re.escape(en.casefold()) + r"(?![a-z])", blob)]
        return (f"Write these product terms in {LANG_NAMES.get(L, L)} exactly like this: "
                + "; ".join(f'"{en}" → "{forms(tr)[0]}"' for en, tr in hits) + ".\n") if hits else ""
