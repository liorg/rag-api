"""Guide → units of chunks. Same chunking as notebook 11 (nb11_build.py), split per source file.

A unit is everything that must be rebuilt together:
  * '<chapter>.md'    — the file's markdown chunks + the records.json rows of that chapter
                        (section records are expanded into the same file's markdown chunks)
  * 'operations.json' — one chunk per API operation
The unit hash covers every input of its chunks, so an unchanged hash means unchanged chunks.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

CHUNKER_VERSION = "nb11-v1"          # bump when the chunking rules below change → full rebuild
MAX_TOKENS, OVERLAP = 384, 48
RR_DOC_TOKENS = 1800                 # reranker limit is 2048 incl. query + instruction
OPERATIONS_UNIT = "operations.json"
ACTION_FIELDS = ["text", "type", "chapter", "screen", "target", "url", "element"]

FRONT_MATTER_RE = re.compile(r"\A---\r?\n(.*?)\r?\n---(?:\r?\n|$)", re.S)
HEADING_RE = re.compile(r"^(#{1,6})[ \t]+(.+)$")


@dataclass
class Chunk:
    id: str
    kind: str
    ord: int
    heading: str | None
    embedding_text: str
    rerank_text: str
    source_chunk_ids: list[str]
    meta: dict = field(default_factory=dict)


@dataclass
class Unit:
    path: str
    unit_hash: str
    title: str | None
    chunks: list[Chunk]


def sha256(*parts: str | bytes) -> str:
    h = hashlib.sha256()
    for p in parts:
        h.update(p if isinstance(p, bytes) else p.encode("utf-8"))
        h.update(b"\x00")
    return h.hexdigest()


def canon(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def split_front_matter(raw: str):
    m = FRONT_MATTER_RE.match(raw)
    if m is None:
        return {}, raw
    meta = yaml.safe_load(m.group(1)) or {}
    if not isinstance(meta, dict):
        raise ValueError("YAML metadata must be a dictionary")
    return meta, raw[m.end():]


def sections(body: str):
    result, heading, buffer = [], "", []
    for line in body.splitlines():
        m = HEADING_RE.match(line)
        if m:
            if buffer:
                result.append({"heading": heading, "text": "\n".join(buffer).strip()})
            heading, buffer = m.group(2).strip(), []
        else:
            buffer.append(line)
    if buffer:
        result.append({"heading": heading, "text": "\n".join(buffer).strip()})
    return [s for s in result if s["text"]]


class Builder:
    """tokenizer: anything with encode(text, add_special_tokens=False) / decode(ids, skip_special_tokens=True)
    — production uses Qwen/Qwen3-Embedding-0.6B at the revision notebook 11 used."""

    def __init__(self, tokenizer):
        self.tok = tokenizer

    def _chunk_text(self, text: str) -> list[str]:
        tokens = self.tok.encode(text, add_special_tokens=False)
        out, step = [], MAX_TOKENS - OVERLAP
        for start in range(0, len(tokens), step):
            end = start + MAX_TOKENS
            out.append(self.tok.decode(tokens[start:end], skip_special_tokens=True))
            if end >= len(tokens):
                break
        return out

    def _cut_rerank(self, text: str) -> str:
        t = self.tok.encode(text, add_special_tokens=False)
        return self.tok.decode(t[:RR_DOC_TOKENS], skip_special_tokens=True) if len(t) > RR_DOC_TOKENS else text

    # ── whole guide ──────────────────────────────────────────────────────────
    def build(self, guide: Path) -> tuple[dict[str, Unit], list[str]]:
        warnings: list[str] = []
        data = {n: json.loads((guide / f"{n}.json").read_text(encoding="utf-8"))
                for n in ("index", "records", "operations")}
        records = data["records"]["records"]
        chapters = data["index"]["chapters"]
        operations = data["operations"]["operations"]

        by_chapter: dict[str, list[dict]] = {}
        for r in records:
            by_chapter.setdefault(r["chapter"], []).append(r)

        units: dict[str, Unit] = {}
        md_files = sorted(guide.glob("*.md"))
        for f in md_files:
            ch_id = f.stem
            raw = f.read_bytes()
            meta, _ = split_front_matter(raw.decode("utf-8"))
            if meta.get("id") and meta["id"] not in chapters:
                warnings.append(f"{f.name}: id '{meta['id']}' is not in index.json — run _build_index.py first")
            units[f.name] = self._md_unit(f.name, raw, chapters.get(ch_id, {}), by_chapter.get(ch_id, []), operations)

        orphan = sorted(set(by_chapter) - {f.stem for f in md_files})
        if orphan:
            warnings.append(f"records.json has chapters with no .md file (stale records.json?): {orphan}")

        units[OPERATIONS_UNIT] = self._operations_unit(operations)
        ids = [c.id for u in units.values() for c in u.chunks]
        dup = {i for i in ids if ids.count(i) > 1}
        if dup:
            raise ValueError(f"duplicate chunk ids across units: {sorted(dup)[:5]}")
        return units, warnings

    # ── one .md file + its records ───────────────────────────────────────────
    def _md_unit(self, name: str, raw: bytes, chapter: dict, recs: list[dict], operations: dict) -> Unit:
        _, body = split_front_matter(raw.decode("utf-8"))
        md = []
        for i, part in enumerate(sections(body)):
            for j, text in enumerate(self._chunk_text(part["text"])):
                md.append({"id": f"{name}::{i}::{j}", "heading": part["heading"],
                           "embedding_text": f"Document: {name}\nSection: {part['heading']}\n{text}"})
        by_id = {c["id"]: c for c in md}
        chunks: list[Chunk] = []
        for c in md:
            chunks.append(Chunk(c["id"], "markdown", len(chunks), c["heading"], c["embedding_text"],
                                self._cut_rerank(c["embedding_text"]), [c["id"]]))
        for r in recs:
            text = f"Chapter: {chapter.get('title', r['chapter'])}\n{r['kind'].capitalize()}: {r['text']}"
            if r.get("keywords"):
                text += "\nKeywords: " + ", ".join(r["keywords"])
            cid, rerank, src, meta = f"record::{r['id']}", text, [f"record::{r['id']}"], {}
            if r["kind"] == "section":
                cand = [c["id"] for c in md if c["heading"] == r["text"]]
                if cand:
                    rerank = text + "\n\n" + "\n\n".join(by_id[i]["embedding_text"] for i in cand)
                    src = cand
            if r["kind"] == "action":
                oid = (r.get("api") or {}).get("operationId")
                meta = {k: r.get(k) for k in ACTION_FIELDS}
                meta["api"] = ({"operationId": oid, "method": operations[oid].get("method"),
                                "path": operations[oid].get("path")} if oid in operations else None)
                for flag in ("mcp", "write"):
                    if flag in r:
                        meta[flag] = r[flag]
            chunks.append(Chunk(cid, r["kind"], len(chunks), r["text"] if r["kind"] == "section" else None,
                                text, self._cut_rerank(rerank), src, meta))
        # actions point at operations: an operation's method/path change must rebuild this unit too
        used_ops = sorted({(r.get("api") or {}).get("operationId") for r in recs if r["kind"] == "action"} - {None})
        unit_hash = sha256(CHUNKER_VERSION, raw, canon(chapter), canon(recs),
                           canon({o: operations.get(o) for o in used_ops}))
        return Unit(name, unit_hash, chapter.get("title"), chunks)

    def _operations_unit(self, operations: dict) -> Unit:
        chunks = []
        for oid, op in operations.items():
            text = f"API operation: {oid.replace('_', ' ')}\nMethod: {op['method']}\nPath: {op['path']}"
            chunks.append(Chunk(f"operation::{oid}", "operation", len(chunks), None, text, text,
                                [f"operation::{oid}"], {"operationId": oid, "method": op["method"], "path": op["path"]}))
        return Unit(OPERATIONS_UNIT, sha256(CHUNKER_VERSION, canon(operations)), "API operations", chunks)
