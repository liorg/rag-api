"""rag.guide_docs / rag.guide_chunks in Postgres (Supabase). One transaction per unit."""
from __future__ import annotations

import json

import psycopg
from pgvector.psycopg import register_vector

LOCK_KEY = 0x6775_6964_6572   # pg advisory lock: one indexer at a time


class PgStore:
    def __init__(self, dsn: str):
        self.conn = psycopg.connect(dsn, autocommit=True)
        self.conn.execute("set search_path = rag, extensions, public")
        register_vector(self.conn)

    def try_lock(self) -> bool:
        return self.conn.execute("select pg_try_advisory_lock(%s)", (LOCK_KEY,)).fetchone()[0]

    def unlock(self):
        self.conn.execute("select pg_advisory_unlock(%s)", (LOCK_KEY,))

    def docs(self) -> dict[str, dict]:
        rows = self.conn.execute(
            "select path, unit_hash, chunker_version, embed_model from guide_docs").fetchall()
        return {r[0]: {"unit_hash": r[1], "chunker_version": r[2], "embed_model": r[3]} for r in rows}

    def embeddings_by_hash(self, hashes: list[str]) -> dict[str, list[float]]:
        if not hashes:
            return {}
        rows = self.conn.execute(
            "select distinct on (content_hash) content_hash, embedding from guide_chunks "
            "where content_hash = any(%s)", (hashes,)).fetchall()
        return {h: e for h, e in rows}

    def replace_unit(self, unit, rows: list[dict], chunker_version: str, embed_model: str, commit: str | None):
        """The unit's old chunks go and the new ones arrive in one transaction:
        a reader never sees a half-written file."""
        with self.conn.transaction():
            self.conn.execute(
                "insert into guide_docs(path, unit_hash, chunker_version, embed_model, title, commit, chunk_count, indexed_at) "
                "values (%s,%s,%s,%s,%s,%s,%s, now()) "
                "on conflict (path) do update set unit_hash=excluded.unit_hash, chunker_version=excluded.chunker_version, "
                "embed_model=excluded.embed_model, title=excluded.title, commit=excluded.commit, "
                "chunk_count=excluded.chunk_count, indexed_at=now()",
                (unit.path, unit.unit_hash, chunker_version, embed_model, unit.title, commit, len(rows)))
            self.conn.execute("delete from guide_chunks where doc_path = %s", (unit.path,))
            with self.conn.cursor() as cur:
                cur.executemany(
                    "insert into guide_chunks(id, doc_path, ord, kind, heading, embedding_text, rerank_text, "
                    "source_chunk_ids, meta, content_hash, embedding) values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                    [(r["id"], unit.path, r["ord"], r["kind"], r["heading"], r["embedding_text"], r["rerank_text"],
                      r["source_chunk_ids"], json.dumps(r["meta"], ensure_ascii=False), r["content_hash"],
                      r["embedding"]) for r in rows])

    def delete_unit(self, path: str):
        self.conn.execute("delete from guide_docs where path = %s", (path,))   # chunks cascade

    def log_run(self, commit, added, changed, deleted, written, embedded, error=None) -> int:
        return self.conn.execute(
            "insert into guide_index_runs(finished_at, commit, added, changed, deleted, chunks_written, embedded, error) "
            "values (now(),%s,%s,%s,%s,%s,%s,%s) returning id", (commit, added, changed, deleted, written, embedded, error)).fetchone()[0]

    def last_commit(self) -> str | None:
        r = self.conn.execute("select commit from guide_index_runs where error is null order by id desc limit 1").fetchone()
        return r[0] if r else None

    # ── תור ה-push-ים (rag.guide_pushes) ──────────────────────────────────────
    def claim_push(self):
        """לוקח את ה-push האחרון שממתין; push-ים ישנים יותר שממתינים מסומנים superseded (האחרון מכיל אותם)."""
        with self.conn.transaction():
            rows = self.conn.execute(
                "select id, commit from guide_pushes where status = 'pending' "
                "order by pushed_at desc, id desc for update skip locked").fetchall()
            if not rows:
                return None
            pid, commit = rows[0]
            self.conn.execute("update guide_pushes set status='running', started_at=now() where id=%s", (pid,))
            if len(rows) > 1:
                self.conn.execute("update guide_pushes set status='superseded', finished_at=now() where id = any(%s)",
                                  ([r[0] for r in rows[1:]],))
            return {"id": pid, "commit": commit, "superseded": len(rows) - 1}

    def finish_push(self, pid, run_id=None, error=None):
        self.conn.execute("update guide_pushes set status=%s, finished_at=now(), run_id=%s, error=%s where id=%s",
                          ("error" if error else "done", run_id, error, pid))
