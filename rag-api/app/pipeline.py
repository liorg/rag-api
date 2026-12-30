"""POST /ask, end to end (ask14 of the notebook): wizard · choice · page only · JSON · search."""
import json
import logging
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor

from .regex_ai import RegexAI
from .retrieval import Retrieval, chapter_best, decide
from .scenario_json import ScenarioJson
from .text import LANG_NAMES, clean, clean_delta, detect_lang
from .wizard import Wizard

log = logging.getLogger("rag.ask")


class Pipeline:
    def __init__(self, cfg, models, llm, terms):
        self.cfg, self.P, self.m, self.llm, self.terms = cfg, cfg["prompts"], models, llm, terms
        self.max_tokens = cfg["models"]["llm"]["max_tokens"]
        self.ret = Retrieval(cfg, models)
        self.json = ScenarioJson(cfg, llm, models)
        self.regex_ai = RegexAI(cfg, llm, terms)
        self.wizard = Wizard(cfg, llm, terms, self.message, self.regex_ai)
        self.pool = ThreadPoolExecutor(8, thread_name_prefix="actions")
        self._tr, self._tr_lock = OrderedDict(), threading.Lock()

    # ── texts ──
    def message(self, kind, lang):
        m = self.cfg["messages"][kind]
        return m["key"], m["fallback"].get(lang, m["fallback"]["en"])

    def _msg(self, res, kind):
        res["message_key"], res["message"] = self.message(kind, res["language"])

    def clear_translations(self):
        with self._tr_lock:
            self._tr.clear()

    def to_en(self, q):
        """English → q itself. Other scripts → Gemma with the product terms, cached."""
        L = detect_lang(q)
        if L == "en":
            return q
        with self._tr_lock:
            if q in self._tr:
                self._tr.move_to_end(q)
                return self._tr[q]
        s = self.llm.chat([{"role": "system", "content": self.terms.translate_system(q, L)}, {"role": "user", "content": q}], 96)
        lines = [x.strip() for x in s.splitlines() if x.strip()]
        s = (lines[0] if lines else "").strip('"“”«»\'').strip()
        with self._tr_lock:
            self._tr[q] = s
            while len(self._tr) > 2000:
                self._tr.popitem(last=False)
        return s

    # ── Gemma ──
    def _generate(self, msgs, q, emit, hold=None):
        """The answer. With emit: deltas while it is written; hold = a marker that must not reach the user."""
        if emit is None:
            return clean(self.llm.chat(msgs, self.max_tokens), q)
        text, buf, open_ = "", "", hold is None
        for d in self.llm.stream(msgs, self.max_tokens):
            text += d
            buf += d
            if not open_:
                if hold in text or len(text.lstrip()) < len(hold) + 4:
                    continue
                open_ = True
                emit("page", None)
            if hold and hold in text:
                break
            out, buf = clean_delta(buf, q), ""
            if out:
                emit("delta", {"text": out})
        if hold and hold in text:
            return hold
        if not open_:
            emit("page", None)
            emit("delta", {"text": clean(text.strip(), q)})
        return clean(text.strip(), q)

    def _answer(self, g, q, top, emit, screen=None, topic=None):
        payload = {"question": q}
        if screen:
            payload["current_screen"] = g.screen_desc(screen)
        if topic:
            payload["topic"] = topic
        payload["sources"] = [{"label": f"S{i}", "id": c["id"], "text": c["rerank_text"]} for i, c in enumerate(top, 1)]
        P = self.P
        system = (P["system"] + P["rules"] + (P["screen"] if screen else "") + (P["clarified"].format(label=topic) if topic else "")
                  + self.terms.answer_terms(detect_lang(q), [c["rerank_text"] for c in top]) + "\n" + P["language"])
        return self._generate([{"role": "system", "content": system},
                               {"role": "user", "content": json.dumps(payload, ensure_ascii=False)}], q, emit)

    def _answer_page(self, g, q, screen, emit):
        p = self.cfg["page_only"]
        chs = g.screen_ch.get(screen, set())
        ids = [i for i in g.ids if g.cat[i]["kind"] == "markdown" and (g.chapter_of(i) or "") in chs]
        size = {i: self.m.count_tokens(g.cat[i]["embedding_text"]) for i in ids}
        if sum(size.values()) > p["page_budget_tokens"]:
            sc = dict(zip(ids, self.m.score(q, [g.cat[i]["rerank_text"] for i in ids])))
            keep, used = set(), 0
            for i in sorted(ids, key=lambda i: -sc[i]):
                if used + size[i] <= p["page_budget_tokens"]:
                    keep.add(i)
                    used += size[i]
            ids = [i for i in ids if i in keep]
        L = detect_lang(q)
        src = [{"label": f"S{k}", "id": i, "text": g.cat[i]["embedding_text"]} for k, i in enumerate(ids, 1)]
        system = self.P["system"] + self.P["rules"] + self.P["page"] + self.terms.answer_terms(L, [s["text"] for s in src]) + "\n" + self.P["language"]
        user = (json.dumps({"current_screen": g.screen_desc(screen), "sources": src}, ensure_ascii=False) + f"\n\nQuestion: {q}\n\nAnswer in "
                + (f"{LANG_NAMES.get(L, L)}, the language of the question" if L != "en" else "the language of the question")
                + ", even though the sources are in English. Keep button names, field names and paths exactly as written in the sources.")
        return self._generate([{"role": "system", "content": system}, {"role": "user", "content": user}], q, emit, hold=p["not_on_page"]), ids

    def _pick_actions(self, g, q, src_ids, screen=None):
        """Gemma chooses 0–2 actions out of those of the sources' chapters. A failure here never fails the answer."""
        a = self.cfg["actions"]
        chs = list(dict.fromkeys(c for c in (g.chapter_of(i) for i in src_ids[:a["chapters"]]) if c))
        cands = (g.screen_actions.get(screen, []) if screen else []) + [x for ch in chs for x in g.ch_actions.get(ch, [])]
        cands = list(dict.fromkeys(cands))
        if not cands:
            return []
        short = lambda x: x.removeprefix("record::")
        user = {"question": q, "candidates": [{"id": short(x), "does": g.actions[x]["text"], "screen": g.actions[x].get("screen")} for x in cands]}
        if screen:
            user["current_screen"] = screen
        schema = {"type": "object", "properties": {"actions": {"type": "array", "maxItems": a["max"], "items": {
            "type": "string", "enum": [short(x) for x in cands]}}}, "required": ["actions"], "additionalProperties": False}
        try:
            out = self.llm.chat([{"role": "system", "content": self.P["action_pick"]},
                                 {"role": "user", "content": json.dumps(user, ensure_ascii=False)}], 80, schema, "actions")
            return g.ui_actions(json.loads(out)["actions"][:a["max"]])
        except Exception as e:
            log.warning("actions: %s", str(e)[:200])
            return []

    # ── flows ──
    def _with_actions(self, g, q, res, src_ids, screen, make_answer):
        fut = self.pool.submit(self._pick_actions, g, q, src_ids, screen)      # in parallel with the answer
        res["answer"] = make_answer()
        res["actions"] = fut.result()

    def _sources(self, res, r, top):
        res.update(top1=round(r["top1"], 3), used=r["used"], blocked=bool(r["blocked"]), sources=[c["id"] for c in top])

    def _search(self, g, q, screen, res, emit, t, r=None):
        q_en = self.to_en(q)
        if r is None:
            r = self.ret.route(g, q, q_en, screen)
            t("retrieve")
        d, opts = decide(g, r, q_en, screen)
        top = self.ret.top_sources(g, r)
        res["type"] = d
        self._sources(res, r, top)
        if d == "clarify":
            best = chapter_best(g, r["ranked"])
            res["options"] = [{**g.chapter_label(c), "score": round(best.get(c, 0.0), 3)} for c in opts]
            self._msg(res, "clarify")
        elif d == "no_info":
            if screen:
                self._msg(res, "vague")
                res["actions"] = g.ui_actions([a.removeprefix("record::") for a in g.screen_actions.get(screen, [])[:4]])
            elif not res["message"]:
                self._msg(res, "no_info")
        else:
            self._meta(res, emit)
            here = screen and any((g.chapter_any(c["id"]) or "") in g.screen_ch.get(screen, ()) for c in top)
            self._with_actions(g, q, res, [c["id"] for c in top], screen if here else None,
                               lambda: self._answer(g, q, top, emit, screen))
            t("generate")

    @staticmethod
    def _meta(res, emit):
        if emit:
            emit("meta", {k: res[k] for k in ("type", "route", "language", "message", "message_key", "sources", "top1")})

    def open_wizard(self, g, lang="en", scenario=None, record=False):
        t0 = time.perf_counter()
        res = self._blank("", lang)
        w = self.wizard.open(g, lang, scenario, record)
        res.update(type="wizard", route="wizard", wizard=w)
        n = w["state"]["from"]
        if n:
            res.update(message_key="guideWizContinue", message=self.terms.text("guideWizContinue", lang).replace("{n}", str(n)), message_vars={"n": n})
        return self._end(res, t0, {})

    @staticmethod
    def _blank(q, lang, screen=None, page_only=False, choice=None):
        return {"question": q, "language": lang, "screen": screen, "page_only": bool(page_only), "choice": choice, "type": None,
                "route": None, "answer": None, "message": None, "message_key": None, "options": [], "actions": [], "sources": [], "top1": None}

    def ask(self, g, question="", screen=None, page_only=False, choice=None, wizard=None, answer=None, emit=None):
        q, t0, marks = (question or "").strip(), time.perf_counter(), {}
        last = [t0]

        def t(name):
            now = time.perf_counter()
            marks[name] = marks.get(name, 0) + round((now - last[0]) * 1000)
            last[0] = now
        res = self._blank(q, detect_lang(q), screen, page_only, choice)

        if wizard is not None or (not choice and not page_only and self.wizard.is_request(q) and not self.json.is_request(q)):
            w = self.wizard.step(g, wizard, answer, res["language"])
            res.update(language=w["state"]["lang"], type="wizard", route="wizard", wizard=w)
            if w.get("done"):
                res.update(w["result"])
            return self._end(res, t0, marks)

        q_en = q if choice else self.to_en(q)
        t("translate")
        if choice:                                                       # after a clarify: only the chosen chapter
            lab = g.chapter_label(choice)
            q_ch = f"{q} ({lab['label']})"
            r = self.ret.route(g, q_ch, self.to_en(q_ch), None, choice)
            t("retrieve")
            top = self.ret.top_sources(g, r)
            res["route"] = "clarified"
            self._sources(res, r, top)
            if r["blocked"]:
                res["type"] = "no_info"
                self._msg(res, "no_info")
            else:
                res["type"] = "answer"
                self._meta(res, emit)
                self._with_actions(g, q, res, [c["id"] for c in top], None, lambda: self._answer(g, q, top, emit, None, lab["label"]))
                t("generate")
        elif page_only and screen:                                       # "search this page"
            r = self.ret.route(g, q, q_en)
            t("retrieve")
            off = (g.chapter_any(r["ranked"][0]["id"]) or "") not in g.screen_ch.get(screen, ())
            if off and r["top1"] >= self.cfg["page_only"]["guard"]:
                res["route"] = "guard"
            else:
                def page_emit(ev, data):
                    if ev == "page":
                        emit("meta", {"type": "answer", "route": "page", "language": res["language"], "message": None,
                                      "message_key": None, "sources": [], "top1": None})
                    else:
                        emit(ev, data)
                ans, ids = self._answer_page(g, q, screen, page_emit if emit else None)
                t("page")
                if self.cfg["page_only"]["not_on_page"] in ans:
                    res["route"] = "not_on_page"
                else:
                    res.update(route="page", type="answer", answer=ans, sources=ids[:5],
                               actions=self._pick_actions(g, q, ids[:3], screen))
                    t("actions")
            if res["route"] != "page":                                   # not here → the whole guide
                self._msg(res, "not_on_page")
                self._search(g, q, None, res, emit, t, r)
        elif not page_only and self.json.is_request(q, q_en):
            res.update(route="json", type="json")
            r = self.ret.route(g, q, q_en)
            t("retrieve")
            out, ids = self.json.generate(g, q, q_en, r["ranked"])
            t("generate")
            obj = out["json"]
            note = clean(self.json.note(q, obj, out["json_warnings"], LANG_NAMES.get(res["language"], res["language"])), q) if obj is not None else ""
            t("note")
            res.update(out, top1=round(r["top1"], 3), used=r["used"], blocked=bool(r["blocked"]), sources=ids,
                       answer=(note + "\n\n" if note else "")
                       + ("```json\n" + json.dumps(obj, ensure_ascii=False, indent=2) + "\n```" if obj is not None else ""))
            self._msg(res, "json_invalid" if out["json_errors"] else "json_draft")
        else:
            res["route"] = "search"
            self._search(g, q, screen, res, emit, t)
        res["question_en"] = q_en if q_en != q else None
        return self._end(res, t0, marks)

    @staticmethod
    def _end(res, t0, marks):
        res["ms"], res["timings"] = round((time.perf_counter() - t0) * 1000), marks
        return res
