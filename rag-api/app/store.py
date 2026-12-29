"""Supabase (schema rag): read the indexed guide, write the question log. Guide files come from GitHub by commit."""
import json
import logging
import queue
import re
import threading

import httpx
import numpy as np
import psycopg

from . import settings

log = logging.getLogger("rag.store")
GUIDE_FILES = ["index.json", "records.json", "05-scenarios.md", "06-components.md"]


def _connect():
    # prepare_threshold=None: safe behind the Supabase pooler
    return psycopg.connect(settings.DATABASE_URL, autocommit=True, connect_timeout=15, prepare_threshold=None)


def current_version(conn=None):
    """(signature, commit) of the last finished indexer run, or of the last finished push when that is newer.
    A push that changes only clarify.json / index.json writes no run, so runs alone are not enough."""
    own = conn is None
    conn = conn or _connect()
    try:
        run = conn.execute("select id, commit, finished_at from rag.guide_index_runs "
                           "where error is null and finished_at is not null order by id desc limit 1").fetchone()
        push = None
        if conn.execute("select to_regclass('rag.guide_pushes')").fetchone()[0]:
            push = conn.execute("select id, commit, finished_at from rag.guide_pushes "
                                "where status = 'done' and finished_at is not null order by id desc limit 1").fetchone()
    finally:
        if own:
            conn.close()
    if run is None and push is None:
        raise RuntimeError("rag.guide_index_runs is empty — run the indexer first")
    newest = push if push and (run is None or push[2] >= run[2]) else run
    return (run and run[0], push and push[0]), newest[1]


def load_rows():
    """All chunks + vectors, in the notebook's catalogue order (markdown, records, operations)."""
    with _connect() as c:
        with c.transaction():
            c.execute("set transaction isolation level repeatable read, read only")
            version = current_version(c)
            embed = [r[0] for r in c.execute("select distinct embed_model from rag.guide_docs").fetchall()]
            rows = c.execute("select id, doc_path, ord, kind, heading, embedding_text, rerank_text, source_chunk_ids, "
                             "embedding::text from rag.guide_chunks").fetchall()
    if not rows:
        raise RuntimeError("rag.guide_chunks is empty — run the indexer first")
    if len(embed) != 1:
        raise RuntimeError(f"rag.guide_docs holds more than one embed_model: {embed} — run the indexer with --full")
    group = {"markdown": 0, "operation": 2}
    rows.sort(key=lambda r: (group.get(r[3], 1), r[1], r[2]))
    vecs = np.array([json.loads(r[8]) for r in rows], dtype=np.float32)
    vecs /= np.linalg.norm(vecs, axis=1, keepdims=True)
    cat = [{"id": r[0], "path": r[1], "kind": r[3], "heading": r[4] or "", "embedding_text": r[5],
            "rerank_text": r[6], "source_chunk_ids": r[7] or []} for r in rows]
    return version, embed[0], cat, vecs


def guide_files(commit):
    """The files that are not in the chunks: chapters, clarify, actions, and the raw 05/06 that hold the JSON rules."""
    if settings.GUIDE_DIR:
        from pathlib import Path
        return {n: (Path(settings.GUIDE_DIR) / n).read_text(encoding="utf-8") for n in GUIDE_FILES}
    if not re.fullmatch(r"[0-9a-f]{40}", commit or ""):
        raise RuntimeError(f"the indexer run has no guide commit ({commit!r}) — run it with --git or --queue")
    d = settings.DATA_DIR / "guide" / commit
    d.mkdir(parents=True, exist_ok=True)
    out = {}
    for n in GUIDE_FILES:
        f = d / n
        if not f.is_file():
            r = httpx.get(f"{settings.GUIDE_RAW}/{commit}/{n}", timeout=30, follow_redirects=True)
            r.raise_for_status()
            tmp = f.with_suffix(".tmp")
            tmp.write_bytes(r.content)
            tmp.replace(f)
        out[n] = f.read_text(encoding="utf-8")
    return out


LOG_COLS = ["question", "language", "screen", "page_only", "choice", "type", "route", "message_key", "answer", "top1",
            "blocked", "question_en", "sources", "options", "actions", "wizard_question", "json_errors", "ms", "timings",
            "guide_commit", "error"]


class QuestionLog:
    """rag.guide_questions, written in the background. A failed write never fails an answer."""
    JSONB = {"timings", "json_errors"}

    def __init__(self):
        self.q = queue.Queue(maxsize=1000)
        threading.Thread(target=self._run, daemon=True, name="question-log").start()

    def put(self, row):
        try:
            self.q.put_nowait(row)
        except queue.Full:
            log.warning("question log is full, row dropped")

    def _run(self):
        sql = (f"insert into rag.guide_questions({', '.join(LOG_COLS)}) values ("
               + ", ".join("%s::jsonb" if c in self.JSONB else "%s" for c in LOG_COLS) + ")")
        conn = None
        while True:
            row = self.q.get()
            vals = [json.dumps(row.get(c), ensure_ascii=False) if c in self.JSONB and row.get(c) is not None
                    else row.get(c) for c in LOG_COLS]
            for attempt in (1, 2):                    # the pooler closes idle connections → reconnect once
                try:
                    if conn is None or conn.closed:
                        conn = _connect()
                    conn.execute(sql, vals)
                    break
                except Exception as e:
                    if conn is not None:
                        conn.close()
                    conn = None
                    if attempt == 2:
                        log.warning("question log: %s", str(e)[:200])
            self.q.task_done()
