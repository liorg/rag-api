"""One immutable snapshot of the guide: chunks + vectors (Supabase) and chapters, clarify, actions, 05/06 (GitHub).
A new indexer run builds a new Guide and swaps it in; a request keeps the one it started with."""
import json
import re

import numpy as np

from .text import camel

FRONT_MATTER = re.compile(r"\A---\r?\n(.*?)\r?\n---(?:\r?\n|$)", re.S)
HEADING = re.compile(r"^(#{1,6})[ \t]+(.+)$")
ACTION_FIELDS = ["text", "type", "chapter", "screen", "target", "url", "element"]


def _sections(raw):
    m = FRONT_MATTER.match(raw)
    out, head, buf = [], "", []
    for line in (raw[m.end():] if m else raw).splitlines():
        h = HEADING.match(line)
        if h:
            if buf:
                out.append((head, "\n".join(buf).strip()))
            head, buf = h.group(2).strip(), []
        else:
            buf.append(line)
    if buf:
        out.append((head, "\n".join(buf).strip()))
    return [(h, t) for h, t in out if t]


class Guide:
    def __init__(self, cfg, version, embed_model, catalog, vecs, files):
        from .scenario_json import Rules
        from .wizard import WizardValues
        self.signature, self.commit = version
        self.embed_model, self.files = embed_model, files
        self.ids = [c["id"] for c in catalog]
        self.cat = {c["id"]: c for c in catalog}
        self.vecs = vecs
        self.pos = {i: k for k, i in enumerate(self.ids)}
        idx = json.loads(files["index.json"])
        self.chapters = idx["chapters"]
        self.actions = {f"record::{r['id']}": {k: r.get(k) for k in ACTION_FIELDS}
                        for r in json.loads(files["records.json"])["records"] if r["kind"] == "action"}
        self._ch19 = next((c for c in self.chapters if c[:2] == "19"), None)
        self.api_chapters = {c for c in self.chapters if c[:2] in ("18", "19")}

        # screens
        no_scope = set(cfg["screen"]["no_scope_chapters"])
        self.screen_ch, self.screen_actions, self.ch_actions = {}, {}, {}
        for ch, meta in self.chapters.items():
            for s in meta.get("screens") or []:
                self.screen_ch.setdefault(s, set()).add(ch)
        for aid, a in self.actions.items():
            if a.get("screen") and a.get("chapter") not in no_scope:
                self.screen_ch.setdefault(a["screen"], set()).add(a["chapter"])
            self.screen_actions.setdefault(a.get("screen"), []).append(aid)
            self.ch_actions.setdefault(a.get("chapter"), []).append(aid)
        self._ch = np.array([self.chapter_of(i) or "" for i in self.ids])
        self._ch_any = np.array([self.chapter_any(i) or "" for i in self.ids])

        # clarify: the guide decides, the config is the fallback
        g, rule = idx.get("clarify"), cfg["clarify"]["rule"]
        self.no_clarify = set(idx.get("no_clarify") or cfg["clarify"]["no_clarify"])
        self.entity = {ch[:2]: t for ch, t in g["terms"].items()} if g else rule["entity"]
        self.verb = g["verbs"] if g else rule["verb"]
        self.verb_ch = g["verb_chapters"] if g else rule["verb_chapters"]
        self.max_options = (g or {}).get("max_options", cfg["clarify"]["max_options"])

        self.rules = Rules(self)                         # raises when a heading in 05/06 was renamed
        self.wizard = WizardValues(self)

    def section(self, fname, heading):
        for h, t in _sections(self.files[fname]):
            if h == heading:
                return t
        raise KeyError(f'the guide has no "{heading}" in {fname} — was the heading renamed?')

    def chapter_of(self, cid):
        if cid in self.actions:
            return self.actions[cid].get("chapter")
        if cid.startswith("record::"):
            return cid.removeprefix("record::").split("#")[0]
        return cid.split(".md::")[0] if ".md::" in cid else None

    def chapter_any(self, cid):
        return self._ch19 if cid.startswith("operation::") else self.chapter_of(cid)

    def page_mask(self, screen):
        return np.isin(self._ch, list(self.screen_ch.get(screen, ())))

    def chapter_mask(self, chapter):
        return self._ch_any == chapter

    def chapter_label(self, ch):
        c = self.chapters.get(ch, {})
        return {"chapter": ch, "label": c.get("label") or c.get("title") or ch,
                "label_key": c.get("label_key") or camel("guideChapter", ch)}

    def screen_desc(self, screen):
        return {"id": screen, "chapters": [self.chapters[c]["title"] for c in sorted(self.screen_ch.get(screen, ()))
                                           if c in self.chapters]}

    def ui_actions(self, ids):
        out = []
        for a in ids:
            x = self.actions.get(f"record::{a}")
            if x:
                out.append({"id": a, "description_key": camel("guideAction", a),
                            **{k: x.get(k) for k in ["text", "type", "screen", "url", "target", "element"]}})
        return out

    def expand(self, ranked):
        """After the ranking: section → its markdown chunks, in rank order, no duplicates."""
        out = {}
        for it in ranked:
            c = self.cat[it["id"]]
            kids = c["source_chunk_ids"] or [c["id"]]
            mapped = c["kind"] == "section" and kids != [c["id"]]
            for cid in kids:
                o = out.setdefault(cid, {"id": cid, "rerank_score": it["rerank_score"], "titles": []})
                if mapped and c["embedding_text"] not in o["titles"]:
                    o["titles"].append(c["embedding_text"])
        for o in out.values():
            o["rerank_text"] = "\n\n".join(o.pop("titles") + [self.cat[o["id"]]["embedding_text"]])
        return list(out.values())
