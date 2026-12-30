"""Plan and apply: only the units whose hash changed are rebuilt."""
from __future__ import annotations

from dataclasses import dataclass, field

from .build import CHUNKER_VERSION, Unit, sha256


@dataclass
class Plan:
    added: list[str] = field(default_factory=list)
    changed: list[str] = field(default_factory=list)
    deleted: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)

    def todo(self) -> list[str]:
        return self.added + self.changed


def plan(units: dict[str, Unit], db: dict[str, dict], embed_model: str, full: bool = False) -> Plan:
    p = Plan()
    for path, u in sorted(units.items()):
        d = db.get(path)
        if d is None:
            p.added.append(path)
        elif full or d["unit_hash"] != u.unit_hash or d["chunker_version"] != CHUNKER_VERSION \
                or d["embed_model"] != embed_model:
            p.changed.append(path)
        else:
            p.unchanged.append(path)
    p.deleted = sorted(set(db) - set(units))
    return p


def apply(p: Plan, units: dict[str, Unit], store, embedder, commit: str | None, log=print) -> dict:
    written = embedded = 0
    for path in p.todo():
        u = units[path]
        hashes = [sha256(embedder.name, c.embedding_text) for c in u.chunks]
        known = store.embeddings_by_hash(hashes)
        missing = [i for i, h in enumerate(hashes) if h not in known]
        fresh = embedder.encode([u.chunks[i].embedding_text for i in missing])
        for i, v in zip(missing, fresh):
            known[hashes[i]] = v
        rows = [{"id": c.id, "ord": c.ord, "kind": c.kind, "heading": c.heading,
                 "embedding_text": c.embedding_text, "rerank_text": c.rerank_text,
                 "source_chunk_ids": c.source_chunk_ids, "meta": c.meta,
                 "content_hash": h, "embedding": known[h]} for c, h in zip(u.chunks, hashes)]
        store.replace_unit(u, rows, CHUNKER_VERSION, embedder.name, commit)
        written += len(rows)
        embedded += len(missing)
        log(f"  {'+' if path in p.added else '~'} {path}: {len(rows)} chunks, {len(missing)} embedded, "
            f"{len(rows) - len(missing)} reused")
    for path in p.deleted:
        store.delete_unit(path)
        log(f"  - {path}")
    return {"written": written, "embedded": embedded}
