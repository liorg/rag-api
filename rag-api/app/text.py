"""Language by script, cleaning, small helpers. Same rules as the notebook (cells 27, 45)."""
import re

LANG_NAMES = {"he": "Hebrew", "ar": "Arabic", "ru": "Russian", "en": "English", "zh": "Chinese", "ja": "Japanese",
              "ko": "Korean", "el": "Greek", "hi": "Hindi", "th": "Thai", "fa": "Persian"}
SCRIPTS = {"he": "[\u0590-\u05ff]", "ar": "[\u0600-\u06ff]", "ru": "[\u0400-\u04ff]", "zh": "[\u4e00-\u9fff]",
           "ja": "[\u3040-\u30ff]", "ko": "[\uac00-\ud7af]", "el": "[\u0370-\u03ff]", "hi": "[\u0900-\u097f]",
           "th": "[\u0e00-\u0e7f]", "fa": "[\u06a9\u06af\u06cc\u067e\u0686\u0698]"}


def detect_lang(t):
    c = {k: len(re.findall(rx, t or "")) for k, rx in SCRIPTS.items()}
    if c["fa"] and c["ar"]:
        c["ar"] = 0                        # Persian = Arabic script + its own letters
    if c["ja"]:
        c["zh"] = 0                        # Japanese text includes kanji
    top = max(c, key=c.get)
    return top if c[top] > 0 else "en"


NIQQUD = re.compile("[\u0591-\u05C7]")
CJK = re.compile("[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]+")


def clean(t, q=""):
    """Gemma sometimes adds niqqud or leaks CJK. Removed, unless the question itself is in that script."""
    t = NIQQUD.sub("", t or "")
    return t if CJK.search(q or "") else re.sub(r'\s*(\(\s*\)|"\s*"|“\s*”)', "", CJK.sub("", t))


def clean_delta(t, q=""):
    t = NIQQUD.sub("", t)
    return t if CJK.search(q or "") else CJK.sub("", t)


def camel(prefix, id_):
    return prefix + "".join(p[:1].upper() + p[1:] for p in re.split(r"[^A-Za-z0-9]+", id_) if p)
