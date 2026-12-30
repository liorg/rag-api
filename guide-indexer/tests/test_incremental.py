"""End to end on a real Postgres + pgvector with the real guide, fake tokenizer and embedder.
    TEST_DATABASE_URL=postgresql://postgres@/postgres?host=/tmp&port=5433 GUIDE=/path/to/guide python -m pytest tests -q
"""
import hashlib, json, os, shutil, sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from indexer.build import Builder, sha256          # noqa: E402
from indexer.store import PgStore                  # noqa: E402
from indexer.sync import apply, plan               # noqa: E402

DSN = os.environ.get("TEST_DATABASE_URL", "postgresql://postgres@/postgres?host=/tmp&port=5433")
GUIDE = Path(os.environ.get("GUIDE", "/tmp/gcheck"))


class Tok:  # whitespace "tokens" — enough to exercise the 384/48 window
    def encode(self, t, add_special_tokens=False): return t.split(" ")
    def decode(self, ids, skip_special_tokens=True): return " ".join(ids)


class Emb:
    name = "fake@1"
    def __init__(self): self.calls = 0
    def encode(self, texts):
        self.calls += len(texts)
        out = []
        for t in texts:
            d = hashlib.sha256(t.encode()).digest() * 32
            v = [b / 255 - .5 for b in d[:1024]]
            n = sum(x * x for x in v) ** .5
            out.append([x / n for x in v])
        return out


@pytest.fixture
def env(tmp_path):
    g = tmp_path / "guide"
    shutil.copytree(GUIDE, g, ignore=shutil.ignore_patterns(".git", "img"))
    s = PgStore(DSN)
    s.conn.execute("update guide_pushes set run_id=null"); s.conn.execute("delete from guide_index_runs"); s.conn.execute("delete from guide_docs")
    return g, s


def run(g, s, e, full=False):
    units, warn = Builder(Tok()).build(g)
    p = plan(units, s.docs(), e.name, full)
    apply(p, units, s, e, "test", log=lambda *_: None)
    return p, warn


def snapshot(s):
    return {r[0]: (r[1], r[2]) for r in s.conn.execute("select id, content_hash, updated_at from guide_chunks")}


def test_incremental(env):
    g, s = env
    e = Emb()

    # 1. first run — every file is new
    p, warn = run(g, s, e)
    assert not p.changed and not p.deleted and len(p.added) > 20 and not warn
    n_chunks = s.conn.execute("select count(*) from guide_chunks").fetchone()[0]
    assert e.calls == len({r[0] for r in s.conn.execute("select content_hash from guide_chunks")})
    before = snapshot(s)

    # 2. nothing changed — nothing written
    e.calls = 0
    p, _ = run(g, s, e)
    assert not p.todo() and not p.deleted and e.calls == 0
    assert snapshot(s) == before

    # 3. one paragraph of 05 — only 05 is rebuilt, and only the edited chunk is embedded again
    f = g / "05-scenarios.md"
    f.write_text(f.read_text().replace("The ↻ button reloads", "The ↻ button RELOADS"), encoding="utf-8")
    e.calls = 0
    p, _ = run(g, s, e)
    assert p.changed == ["05-scenarios.md"] and not p.added and not p.deleted
    assert e.calls == 1                       # one markdown chunk changed text; the rest reused
    after = snapshot(s)
    others = {i for i in before if not i.startswith("05-scenarios.md::") and
              s.conn.execute("select doc_path from guide_chunks where id=%s", (i,)).fetchone()[0] != "05-scenarios.md"}
    assert all(after[i] == before[i] for i in others)      # other files' rows not even rewritten

    # 4. a new chapter: .md + its index/records entries (what _build_index.py produces)
    (g / "26-new.md").write_text("---\nid: 26-new\ntitle: New\n---\n# 26. New\n\nBrand new chapter text.\n",
                                 encoding="utf-8")
    idx = json.loads((g / "index.json").read_text()); idx["chapters"]["26-new"] = {"title": "New"}
    (g / "index.json").write_text(json.dumps(idx), encoding="utf-8")
    rec = json.loads((g / "records.json").read_text())
    rec["records"].append({"id": "26-new", "kind": "chapter", "text": "New", "chapter": "26-new"})
    (g / "records.json").write_text(json.dumps(rec), encoding="utf-8")
    p, warn = run(g, s, e)
    assert p.added == ["26-new.md"] and not p.changed and not warn
    assert s.conn.execute("select count(*) from guide_chunks where doc_path='26-new.md'").fetchone()[0] == 2

    # 5. the file is removed — its rows go, nothing else moves
    (g / "26-new.md").unlink()
    rec["records"] = [r for r in rec["records"] if r["chapter"] != "26-new"]
    (g / "records.json").write_text(json.dumps(rec), encoding="utf-8")
    p, _ = run(g, s, e)
    assert p.deleted == ["26-new.md"] and not p.todo()
    assert s.conn.execute("select count(*) from guide_chunks where doc_path='26-new.md'").fetchone()[0] == 0

    # 6. an operation's path changes — operations.json and every chapter whose action uses it
    ops = json.loads((g / "operations.json").read_text())
    ops["operations"]["scenario_create"]["path"] += "/v2"
    (g / "operations.json").write_text(json.dumps(ops), encoding="utf-8")
    p, _ = run(g, s, e)
    assert "operations.json" in p.changed and "05-scenarios.md" in p.changed and "04-contacts.md" not in p.changed
    meta = s.conn.execute("select meta from guide_chunks where id='record::new-scenario'").fetchone()[0]
    assert meta["api"]["path"].endswith("/v2")

    # 7. search works and total is back to the start
    assert s.conn.execute("select count(*) from guide_chunks").fetchone()[0] == n_chunks
    v = Emb().encode([s.conn.execute("select embedding_text from guide_chunks where id='record::new-scenario'").fetchone()[0]])[0]
    top = s.conn.execute("select id from match_guide_chunks(%s::vector, 3)", (str(v),)).fetchall()
    assert top[0][0] == "record::new-scenario"
