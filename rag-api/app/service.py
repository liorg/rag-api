"""Startup, refresh, and the question log around the pipeline."""
import logging
import threading
import time

from . import config, settings, store
from .guide import Guide
from .llm import LLM
from .pipeline import Pipeline
from .terms import Terms

log = logging.getLogger("rag")


class Service:
    def __init__(self, models=None, llm=None):
        self.cfg = config.load(settings.CONFIG_PATH)
        self.terms = Terms(self.cfg)
        self.terms.refresh()
        version, embed_model, cat, vecs = store.load_rows()
        self.guide = Guide(self.cfg, version, embed_model, cat, vecs, store.guide_files(version[1]))   # before the models: fails in seconds
        if models is None:
            from .models import Models
            models = Models(self.cfg, embed_model)
        self.models = models
        self.llm = llm or LLM(self.cfg["models"]["llm"]["seed"])
        self.pipe = Pipeline(self.cfg, models, self.llm, self.terms)
        self.qlog = store.QuestionLog()
        self.refresh_error = None
        self._announce()
        if settings.REFRESH_SECONDS > 0:
            threading.Thread(target=self._refresh_loop, daemon=True, name="refresh").start()

    def _announce(self):
        g = self.guide
        log.info("guide %s: %d chunks, %d chapters, %d actions, %d step types, terms from %s", (g.commit or "?")[:12], len(g.ids),
                 len(g.chapters), len(g.actions), len(g.rules.side), self.terms.source)
        if g.commit != self.cfg.get("guide_commit"):
            log.info("the config was measured on guide %s", (self.cfg.get("guide_commit") or "?")[:12])

    def refresh(self):
        """A new indexer run → a new Guide. It does not build? The old one keeps answering, and /health says why."""
        if store.current_version()[0] != self.guide.signature:
            version, embed_model, cat, vecs = store.load_rows()
            if embed_model != self.guide.embed_model:
                raise RuntimeError(f"the index moved to {embed_model} — restart rag-api")
            self.guide = Guide(self.cfg, version, embed_model, cat, vecs, store.guide_files(version[1]))
            self._announce()
        if time.time() - self.terms.loaded_at > settings.TERMS_TTL and self.terms.refresh():
            self.pipe.clear_translations()

    def _refresh_loop(self):
        while True:
            time.sleep(settings.REFRESH_SECONDS)
            try:
                self.refresh()
                self.refresh_error = None
            except Exception as e:
                self.refresh_error = str(e)[:300]
                log.warning("refresh: %s", self.refresh_error)

    def health(self):
        llm, rerank = self.llm.healthy(), self.models.healthy()
        ok = llm and rerank
        g = self.guide
        return ok, {"ok": ok, "llm": llm, "rerank": rerank, "guide_commit": g.commit, "chunks": len(g.ids), "terms": self.terms.source,
                    "regex_words": {k: len(w) for k, w in self.terms.regex_words.items()}, "refresh_error": self.refresh_error, "version": settings.VERSION}

    def ask(self, req, emit=None):
        g = self.guide
        try:
            res = self.pipe.ask(g, **req, emit=emit)
        except Exception as e:
            if req.get("wizard") is None:
                self._log({"question": req["question"], "screen": req["screen"], "page_only": req["page_only"], "choice": req["choice"],
                           "error": f"{type(e).__name__}: {e}"[:500]}, g)
            raise
        return self._done(g, res)

    def wizard(self, state=None, answer=None, lang="en", scenario=None, record=False):
        """The wizard without the chat: opens it (empty, or on the designer's scenario) or takes the next answer."""
        g = self.guide
        res = self.pipe.ask(g, wizard=state, answer=answer) if state is not None else self.pipe.open_wizard(g, lang, scenario, record)
        res["steps"] = self.pipe.wizard.steps(g, res["wizard"]["state"])
        return self._done(g, res)

    def _done(self, g, res):
        w = res.get("wizard")
        row = {**res, "options": [o["chapter"] for o in res["options"]], "actions": [a["id"] for a in res["actions"]]}
        if w is not None:                         # which question the user reached — not the texts of the scenario
            row.update(question=res["question"] or "(wizard)", answer=None, json_errors=None,
                       wizard_question="done" if w.get("done") else w["question"]["qid"])
        self._log(row, g)
        return {k: v for k, v in res.items() if k not in ("question_en", "blocked", "timings")}

    def _log(self, row, g):
        row = {"page_only": False, "sources": [], "options": [], "actions": [], **row, "guide_commit": g.commit}
        self.qlog.put({c: row.get(c) for c in store.LOG_COLS})
