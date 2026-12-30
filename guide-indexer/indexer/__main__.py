"""python -m indexer --guide /path/to/scenariobot-guide        (or --git to clone/fetch)

Exit codes: 0 ok · 2 another indexer holds the lock · 1 error."""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

from .build import Builder
from .sync import apply, plan


def checkout(repo: str, ref: str, dest: Path) -> Path:
    if not (dest / ".git").is_dir():
        dest.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "clone", "--quiet", repo, str(dest)], check=True)
    subprocess.run(["git", "-C", str(dest), "fetch", "--quiet", "origin"], check=True)
    subprocess.run(["git", "-C", str(dest), "checkout", "--quiet", "--detach",
                    ref if ref != "main" else "origin/main"], check=True)
    return dest


def head(guide: Path) -> str | None:
    try:
        return subprocess.check_output(["git", "-C", str(guide), "rev-parse", "HEAD"], text=True).strip()
    except Exception:
        return None


def main(argv=None):
    ap = argparse.ArgumentParser(prog="indexer")
    ap.add_argument("--guide", type=Path, help="local guide checkout")
    ap.add_argument("--git", action="store_true", help="clone/fetch GUIDE_REPO@GUIDE_REF into GUIDE_DIR")
    ap.add_argument("--full", action="store_true", help="rebuild every unit")
    ap.add_argument("--dry-run", action="store_true", help="print the plan, write nothing")
    ap.add_argument("--queue", action="store_true",
                    help="index the latest pending push from rag.guide_pushes (implies --git); nothing pending → exit 0")
    a = ap.parse_args(argv)

    push = None
    if a.queue:
        from .store import PgStore as _S
        push = _S(os.environ["DATABASE_URL"]).claim_push()
        if push is None:
            print("no pending push"); return 0
        print(f"push #{push['id']} commit {push['commit'][:12]}" + (f" (+{push['superseded']} older superseded)" if push['superseded'] else ""))
        os.environ["GUIDE_REF"] = push["commit"]; a.git = True
    if a.git:
        guide = checkout(os.environ.get("GUIDE_REPO", "https://github.com/liorg/scenariobot-guide"),
                         os.environ.get("GUIDE_REF", "main"), Path(os.environ.get("GUIDE_DIR", "/data/guide")))
    elif a.guide:
        guide = a.guide
    else:
        ap.error("--guide or --git")
    try:
        return _index(a, guide, push)
    except Exception as e:
        if push:
            from .store import PgStore as _S
            _S(os.environ["DATABASE_URL"]).finish_push(push["id"], error=repr(e)[:500])
        raise


def _index(a, guide, push):
    commit = head(guide)
    from .embed import load_tokenizer, EMBED_REPO, EMBED_REV
    units, warnings = Builder(load_tokenizer()).build(guide)
    for w in warnings:
        print("⚠", w)

    from .store import PgStore
    store = PgStore(os.environ["DATABASE_URL"])
    if not store.try_lock():
        print("another indexer is running"); return 2
    try:
        embed_name = f"{EMBED_REPO}@{EMBED_REV}"
        p = plan(units, store.docs(), embed_name, a.full)
        print(f"commit {commit and commit[:12]} | {len(units)} units: +{len(p.added)} ~{len(p.changed)} "
              f"-{len(p.deleted)} ={len(p.unchanged)}")
        if a.dry_run or not (p.todo() or p.deleted):
            # no chunk changed, but index.json / clarify.json may have: rag-api learns of a new commit from the run
            if not a.dry_run and (push or commit != store.last_commit()):
                run_id = store.log_run(commit, [], [], [], 0, 0)
                if push:
                    store.finish_push(push["id"], run_id=run_id)
            return 0
        t = time.time()
        from .embed import BgeM3
        embedder = BgeM3() if p.todo() else type("E", (), {"name": embed_name})()
        try:
            r = apply(p, units, store, embedder, commit)
        except Exception as e:
            store.log_run(commit, p.added, p.changed, p.deleted, 0, 0, repr(e)); raise
        run_id = store.log_run(commit, p.added, p.changed, p.deleted, r["written"], r["embedded"])
        if push:
            store.finish_push(push["id"], run_id=run_id)
        print(f"done in {time.time() - t:.1f}s: {r['written']} chunks written, {r['embedded']} embedded")
        return 0
    finally:
        store.unlock()


if __name__ == "__main__":
    sys.exit(main())
