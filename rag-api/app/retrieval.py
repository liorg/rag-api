"""dual_max retrieval + the answer / clarify / no_info decision (notebook cells 27, 36, 42).
The search is exact over the vectors in memory: chapter, screen and page filters need more than match_guide_chunks gives."""
import re
from concurrent.futures import ThreadPoolExecutor

import numpy as np

API_WORDS = ["api", "endpoint", "token", "curl", "request", "http", "rest", "json", "webhook", "operation"]


def _word(t, terms, tail):
    return any(re.search(rf"\b{re.escape(w)}{tail}\b", t) for w in terms)


class Retrieval:
    def __init__(self, cfg, models):
        r, s = cfg["retrieval"], cfg["screen"]
        self.m = models
        self.pool = ThreadPoolExecutor(8, thread_name_prefix="rerank")
        self.mode, self.rerank_k, self.api_penalty = r["mode"], r.get("rerank_k", 40), r.get("api_penalty", 0.0)
        self.k, self.thr, self.tr_thr, self.n_src = r["candidate_k"], r["threshold"], r["tr_threshold"], r["top_sources"]
        self.api_rx = re.compile(r"\b(" + "|".join(r.get("api_words") or API_WORDS) + r")s?\b")
        self.bonus, self.extra_k = s["bonus"], s["page_extra_k"]

    def route(self, g, q, q_en, screen=None, chapter=None):
        """→ ranked, top1, used, blocked. q_en is q itself (same object) for an English question."""
        if self.mode == "base" or q_en is q:
            return self._single(g, q, q_en, screen, chapter)
        so = g.vecs @ self.m.embed(q)
        se = g.vecs @ self.m.embed(q_en)
        a, b = self._top(g, so, chapter), self._top(g, se, chapter)
        both = [x for p in zip(a, b) for x in p]
        order = list(dict.fromkeys(both + a + b))[:self.rerank_k]
        pm = g.page_mask(screen) if screen else None
        if pm is not None and not chapter:
            order += [i for i in np.argsort(-se, kind="stable") if pm[i] and i not in order][:self.extra_k]
            order = order[:self.rerank_k]                # as measured: the page's candidates only fill free places
        docs = [g.cat[g.ids[i]]["rerank_text"] for i in order]
        first = self.pool.submit(self.m.score, q, docs)          # both queries at once
        s_e = [round(x, 4) for x in self.m.score(q_en, docs)]
        s_o = [round(x, 4) for x in first.result()]
        pen = 0.0 if self.api_rx.search(q_en.lower()) else self.api_penalty
        ranked = []
        for r, (i, x, y) in enumerate(zip(order, s_o, s_e), 1):
            cid = g.ids[i]
            adj = max(x, y) - (pen if (g.chapter_any(cid) or "") in g.api_chapters else 0.0)
            ranked.append({"id": cid, "r": r, "raw": adj,
                           "rerank_score": adj + (self.bonus if pm is not None and pm[i] else 0.0)})
        self._sort(ranked)
        return {"ranked": ranked, "top1": ranked[0]["raw"], "used": self.mode,
                "blocked": max(s_o) < self.thr and max(s_e) < self.tr_thr}

    def _top(self, g, sims, chapter):
        srt = np.argsort(-sims, kind="stable")
        if chapter:
            m = g.chapter_mask(chapter)
            return [i for i in srt if m[i]][:self.k]
        return list(srt[:self.k])

    @staticmethod
    def _sort(ranked):
        ranked.sort(key=lambda c: (-c["rerank_score"], c["r"], c["id"]))

    def _rank(self, g, q, screen, chapter):
        sims = g.vecs @ self.m.embed(q)
        order = self._top(g, sims, chapter)
        pm = g.page_mask(screen) if screen else None
        if pm is not None and not chapter:
            order += [i for i in np.argsort(-sims, kind="stable") if pm[i] and i not in order][:self.extra_k]
        sc = self.m.score(q, [g.cat[g.ids[i]]["rerank_text"] for i in order])
        ranked = [{"id": g.ids[i], "r": r, "raw": s, "rerank_score": s + (self.bonus if pm is not None and pm[i] else 0.0)}
                  for r, (i, s) in enumerate(zip(order, sc), 1)]
        self._sort(ranked)
        return ranked

    def _single(self, g, q, q_en, screen, chapter):
        ranked = self._rank(g, q, screen, chapter)
        top, used, thr = ranked[0]["raw"], "original", self.thr
        if top < self.thr and q_en is not q:
            r2 = self._rank(g, q_en, screen, chapter)
            if r2[0]["raw"] > top:
                ranked, top, used, thr = r2, r2[0]["raw"], "translated", self.tr_thr
        return {"ranked": ranked, "top1": top, "used": used, "blocked": top < thr}

    def top_sources(self, g, r):
        return g.expand(r["ranked"])[:self.n_src]


def chapter_best(g, ranked):
    best = {}
    for c in ranked:
        ch = g.chapter_any(c["id"])
        if ch in g.chapters and ch not in g.no_clarify and c["raw"] > best.get(ch, -9):
            best[ch] = c["raw"]
    return best


def decide(g, r, q_en, screen=None):
    """→ ('answer' | 'clarify' | 'no_info', chapters). A general verb with no product noun = ambiguous;
    on a screen the screen is the object, so nothing is asked."""
    if not screen:
        t = q_en.lower()
        verbs = [v for v, terms in g.verb.items() if _word(t, terms, "(s|ing)?")]
        if verbs and not any(_word(t, terms, "(s|es|d|ed|ing)?") for terms in g.entity.values()):
            chs = list(dict.fromkeys(c for v in verbs for c in g.verb_ch[v]))
            if len(chs) >= 2:
                best = chapter_best(g, r["ranked"])
                chs.sort(key=lambda c: -best.get(c, -9))
                return "clarify", chs[:g.max_options]
    return ("no_info" if r["blocked"] else "answer"), []
