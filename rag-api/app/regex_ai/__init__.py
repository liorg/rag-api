"""Regex AI: a condition in words → JSON conditions (Gemma) → regex (compiler). rules.py and compiler.py are the
botbackend files, unchanged: do not edit rules.py, every change there means measuring the 20 cases again.
The guard is code, not prompt. Its words ("space", "or") come from i18n: regexWordSpace, regexWordOr."""
import copy
import json
import re
import time

from .compiler import SCHEMA, compile_condition, normalize_dsl
from .rules import RULES

RETRY_ALTERNATIVES = ("The result must accept each of these exactly: {values}. Use one condition that lists all the allowed values. "
                      "Return the JSON again.")
_QUOTED = re.compile(r'"([^"]+)"|“([^”]+)”|«([^»]+)»')


def _values(d):
    for c in d.get("conditions") or []:
        v = c.get("value")
        yield from (v if isinstance(v, list) else [v] if isinstance(v, str) else [])


def _foreign(d, request):
    """Values with letters that the request does not hold — the model copied them from an example in RULES."""
    r = request.casefold()
    return [v for v in _values(d) if re.search(r"[^\W\d_]", v or "") and v.casefold() not in r]


def _any_of(words):
    """Latin and Cyrillic with word boundaries; Hebrew and Arabic without, because of prefixes ("והרווח")."""
    return "|".join(rf"\b{re.escape(w)}\b" if re.match(r"[A-Za-z\u0400-\u04FF]", w) else re.escape(w)
                    for w in sorted(set(words), key=len, reverse=True))


def _trim(d, request, space_words):
    """Spaces nobody asked for: a space condition, a blank value, a blank at the edge of a value. → how many were removed."""
    n, cs = 0, d.get("conditions") or []
    if space_words and not re.search(_any_of(space_words), request, re.I):
        keep = [c for c in cs if not (c.get("type") == "space" or (isinstance(c.get("value"), str) and c["value"] and not c["value"].strip()))]
        n += len(cs) - len(keep)
        cs[:] = keep
    strip = lambda v: v.strip() if isinstance(v, str) and v.strip() and v not in request else v
    for c in cs:
        v = c.get("value")
        new = [strip(x) for x in v] if isinstance(v, list) else strip(v)
        if new != v:
            n += sum(x != y for x, y in zip(v, new)) if isinstance(v, list) else 1
            c["value"] = new
    return n


def _rejected(rx, request, or_words):
    """"X", "Y" or "Z": every quoted value must pass the regex. → those that do not."""
    sep = "," + ("|" + _any_of(or_words) if or_words else "")
    if not re.search(rf'["”»]\s*(?:{sep})\s*["“«]', request, re.I):
        return []
    vals = [next(g for g in m if g) for m in _QUOTED.findall(request)]
    return [v for v in vals if not re.search(rx, v)] if len(vals) > 1 else []


class RegexAI:
    def __init__(self, cfg, llm, terms):
        c = cfg["regex_ai"]
        self.llm, self.terms, self.max_tokens = llm, terms, c["max_tokens"]
        self.rules, self.guard = RULES + c["rules_suffix"], c["guard"]

    def generate(self, text):
        text, t0 = text.strip(), time.perf_counter()
        words = self.terms.regex_words
        msgs = [{"role": "system", "content": self.rules}, {"role": "user", "content": text}]
        data = err = rx = None
        tries, fixes = 0, []

        def again(raw, message, values):
            return msgs + [{"role": "assistant", "content": raw}, {"role": "user", "content": message.replace("{values}", values)}]
        for _ in range(1 + self.guard["retries"]):
            tries += 1
            rx = None
            raw = self.llm.chat(msgs, self.max_tokens, SCHEMA, "conditions")
            try:
                data = json.loads(raw)
            except json.JSONDecodeError as e:
                data, err = None, f"JSON: {e}"
                continue
            bad = _foreign(data, text)
            if bad:
                err = f"values not in the request: {bad}"
                msgs = again(raw, self.guard["retry_message"], ", ".join(bad))
                continue
            if _trim(data, text, words["space"]):
                fixes.append("trim")
            try:
                rx = compile_condition(normalize_dsl(copy.deepcopy(data), text))
                re.compile(rx)
            except Exception as e:                          # an unsupported condition: no regex, the reason in error
                rx, err = None, f"{type(e).__name__}: {e}"
                continue
            miss = _rejected(rx, text, words["or"])
            if not miss:
                err = None
                break
            rx, err = None, f"regex rejects allowed values: {miss}"
            msgs = again(raw, RETRY_ALTERNATIVES, ", ".join(f'"{v}"' for v in miss))
        return {"regex": rx, "json": data, "error": err, "tries": tries, "fixes": fixes, "ms": round((time.perf_counter() - t0) * 1000)}
