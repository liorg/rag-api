"""GUIDE_DIR=../../scenariobot-guide python -m pytest tests -q   (no GPU, no DB: fake models, chunks built from the guide)"""
import json
import os
import re
import time
from pathlib import Path

import numpy as np
import pytest

os.environ.setdefault("DATA_DIR", "/tmp/rag-api-test")
os.environ["REFRESH_SECONDS"] = "0"
from app import settings, store  # noqa: E402
from app.guide import _sections  # noqa: E402
from app.llm import LLMError  # noqa: E402
from app.main import create_app  # noqa: E402
from app.service import Service  # noqa: E402
from app.terms import Terms  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

GUIDE = Path(settings.GUIDE_DIR or "../../scenariobot-guide")
pytestmark = pytest.mark.skipif(not (GUIDE / "index.json").is_file(), reason="set GUIDE_DIR")


def words(t):
    return set(re.findall(r"\w+", t.lower()))


class FakeModels:
    def embed(self, t):
        v = np.zeros(1024, dtype=np.float32)
        for w in words(t):
            v[sum(map(ord, w)) * 31 % 1024] += 1
        return v / (np.linalg.norm(v) or 1)

    def score(self, q, docs):
        a = words(q)
        return [min(0.99, len(a & words(d)) / max(1, len(a))) for d in docs]

    def count_tokens(self, t):
        return len(t.split())

    up = True

    def healthy(self):
        return self.up


class FakeLLM:
    down = False
    page = "Press + New [S1]."

    bad_first = False

    def chat(self, m, max_tokens, schema=None, name="out"):
        if self.down:
            raise LLMError("down")
        s = m[0]["content"]
        if s.startswith("You translate"):
            return "How do I add a new one?"
        if name == "conditions":
            v = "שלום" if self.bad_first and len(m) == 2 else "ORDER-"
            return json.dumps({"conditions": [{"type": "starts_with", "value": v, "count": None}, {"type": "digits", "value": None, "count": 5}], "whole_input": True})
        if schema:
            return '{"actions": []}'
        if s.startswith("Write one regular"):
            return r"^ORDER-\d{5}$"
        return self.page if "NOT_ON_PAGE" in s else "Press + New [S1]."

    def stream(self, m, max_tokens):
        t = self.chat(m, max_tokens)
        yield from (t[i:i + 3] for i in range(0, len(t), 3))

    def healthy(self):
        return not self.down


@pytest.fixture
def env(monkeypatch):
    m, llm = FakeModels(), FakeLLM()
    cat = []
    for f in sorted(GUIDE.glob("*.md")):
        for n, (h, t) in enumerate(_sections(f.read_text(encoding="utf-8"))):
            cat.append({"id": f"{f.name}::{n}::0", "path": f.name, "kind": "markdown", "heading": h, "source_chunk_ids": [],
                        "embedding_text": f"Document: {f.name}\nSection: {h}\n{t}"})
            cat[-1]["rerank_text"] = cat[-1]["embedding_text"]
    vecs = np.array([m.embed(c["embedding_text"]) for c in cat])
    db = {"version": ((1, None), "a" * 40), "embed": "BAAI/bge-m3@x"}
    logged = []
    monkeypatch.setattr(settings, "GUIDE_DIR", str(GUIDE))
    monkeypatch.setattr(store, "load_rows", lambda: (db["version"], db["embed"], cat, vecs))
    monkeypatch.setattr(store, "current_version", lambda conn=None: db["version"])
    monkeypatch.setattr(store, "QuestionLog", lambda: type("L", (), {"put": staticmethod(logged.append)}))

    def refresh(self):
        self.source, self.loaded_at = "test", time.time()
        self.terms = {"he": {"Scenario": "תרחיש"}}
        self.regex_words = {"space": ["space", "רווח"], "or": ["or", "או"]}
        return False
    monkeypatch.setattr(Terms, "refresh", refresh)
    app = create_app(lambda: Service(models=m, llm=llm))
    with TestClient(app) as c:
        c.svc, c.llm, c.models, c.db, c.logged = app.state.svc, llm, m, db, logged
        c.ask = lambda **k: c.post("/ask", json=k)
        yield c


def run(c, first, answers):
    r = c.ask(question=first).json()
    for qid, a in answers:
        assert r["type"] == "wizard" and r["wizard"]["question"]["qid"] == qid, r["wizard"]
        r = c.ask(wizard=r["wizard"]["state"], answer=a).json()
    return r


START = [("record", "no"), ("name", "Test one"), ("event", "trigger")]


def test_answer_clarify_choice(env):
    r = env.ask(question="How do I publish a scenario?").json()
    assert r["type"] == "answer" and r["answer"] and r["sources"]
    r = env.ask(question="איך מוסיפים חדש?").json()
    assert r["type"] == "clarify" and r["message_key"] == "guideClarifyQuestion" and len(r["options"]) >= 2
    r = env.ask(question="איך מוסיפים חדש?", choice="05-scenarios").json()
    assert r["route"] == "clarified" and all(s.startswith("05-") for s in r["sources"])
    assert env.ask(question="How do I add a new one?", screen="screen-schedules").json()["type"] != "clarify"
    assert env.logged[1]["question_en"] == "How do I add a new one?"


def test_page_only(env):
    r = env.ask(question="How do I add a new one?", screen="screen-scenarios", page_only=True).json()
    assert r["route"] == "page"
    env.llm.page = "NOT_ON_PAGE"
    r = env.ask(question="How do I add a new one?", screen="screen-scenarios", page_only=True).json()
    assert r["route"] == "not_on_page" and r["message_key"] in ("guideNotOnPage", "guideClarifyQuestion")
    assert "NOT_ON_PAGE" not in (r["answer"] or "")


def test_wizard_settings_and_arrows(env):
    r = run(env, "בנה לי תרחיש", START + [
        ("interval", "1m"), ("expect_type", "text"), ("text_match", "exact"), ("text_value", "Ready"), ("advanced", "no"), ("send_kind", "input"),
        ("send_value", "Check"), ("send_pause", "5s"), ("expect_type", "text"), ("text_match", "contain"), ("text_value", "Done"), ("advanced", "yes"),
        ("arrow_before", "wait_until"), ("arrow_max", "2"), ("on_failure", "retry"), ("retry_count", 2), ("ttl", "2m30s"), ("send_kind", "done")])
    assert r["type"] == "json" and not r["json_errors"] and r["language"] == "he"
    j = r["json"]
    assert j["interval"] == {"mins": 1, "secs": 0} and [s["type"] for s in j["canvas"]] == ["text", "input", "text"]
    assert j["arrowData"] == {"1": {"type": "time", "mins": 0, "secs": 5}, "2": {"type": "waitUntil", "maxSkips": 2}}
    assert j["canvas"][2]["onFailure"] == {"action": "retry", "retryCount": 2} and j["canvas"][2]["ttl"] == {"mins": 2, "secs": 30}
    assert r["actions"][1]["filename"] == "Test_one.json"


def test_wizard_refuses_and_keeps_state(env):
    r = run(env, "Build me a scenario", START[:1])
    st = r["wizard"]["state"]
    bad = env.ask(wizard=st, answer=" ").json()["wizard"]
    assert bad["question"]["error"]["key"] == "guideWizEmpty" and bad["state"] == st
    r = run(env, "Build me a scenario", START + [("interval", "default"), ("expect_type", "agent_transfer"), ("agent_kind", "human"), ("agent_match", "format")])
    bad = env.ask(wizard=r["wizard"]["state"], answer="Hello Dana").json()["wizard"]["question"]
    assert bad["qid"] == "agent_format" and bad["error"]["key"] == "guideWizNeedName"


def test_wizard_recording_and_pattern(env):
    r = run(env, "Build me a scenario", [("record", "yes")])
    assert r["type"] == "recording" and r["actions"][0]["id"] == "run-playback"
    r = run(env, "Build me a scenario", START + [("interval", "default"), ("expect_type", "text"), ("text_match", "pattern"), ("text_value", "Exactly ORDER- and 5 digits, starts with ORDER-"),
                                                 ("advanced", "no"), ("send_kind", "done")])
    assert r["json"]["canvas"][0]["value"] == r"^ORDER-[0-9]{5}$"
    assert all("ORDER" not in json.dumps(x, ensure_ascii=False) for x in env.logged)     # typed scenario texts are not logged


def test_bad_input(env):
    assert env.ask(question=" ").status_code == 422
    assert env.ask(question="x", choice="nope").status_code == 422
    assert env.ask(wizard={"v": 1}, answer="x").status_code == 400
    assert env.ask(question="How do I publish a scenario?", screen="screen-unknown").json()["screen"] is None


def test_llm_down(env):
    env.llm.down = True
    assert env.ask(question="How do I publish a scenario?").status_code == 503
    assert env.get("/health").status_code == 503
    assert "event: error" in env.post("/ask/stream", json={"question": "How do I publish a scenario?"}).text
    assert env.ask(question="Build me a scenario").json()["type"] == "wizard"             # the wizard needs no model
    assert env.logged[0]["error"].startswith("LLMError")


def test_refresh(env, monkeypatch):
    old = env.svc.guide
    env.svc.refresh()
    assert env.svc.guide is old
    env.db["version"] = ((2, None), "b" * 40)
    env.svc.refresh()
    assert env.svc.guide is not old and env.svc.guide.commit == "b" * 40
    good, files = env.svc.guide, store.guide_files("b" * 40)
    env.db["version"] = ((3, None), "c" * 40)                                             # a renamed heading: keep the old guide
    monkeypatch.setattr(store, "guide_files", lambda c: {**files, "05-scenarios.md": files["05-scenarios.md"].replace("Rules for generating", "Rules of")})
    with pytest.raises(KeyError):
        env.svc.refresh()
    assert env.svc.guide is good and env.ask(question="How do I publish a scenario?").status_code == 200
    env.db["version"], env.db["embed"] = ((4, None), "d" * 40), "BAAI/bge-m3@other"
    with pytest.raises(RuntimeError):
        env.svc.refresh()


def test_regex(env):
    ask = lambda t: env.post("/regex", json={"text": t})
    q = 'starts with "ORDER-" then exactly 5 digits'
    r = ask(q).json()
    assert re.search(r["regex"], "ORDER-12345") and not re.search(r["regex"], "ORDER-123456") and r["tries"] == 1
    env.llm.bad_first = True                                      # a value copied from the examples → second try
    assert ask(q).json()["tries"] == 2 and ask(q).json()["regex"] == r["regex"]
    assert ask("").status_code == 422
    env.llm.down = True
    assert ask(q).status_code == 503


def test_regex_guard():
    from app.regex_ai import _rejected, _trim
    d = {"conditions": [{"type": "starts_with", "value": "ORDER "}, {"type": "space", "value": None}, {"type": "one_of", "value": ["a ", "b"]}]}
    assert _trim(d, "ORDER-, a, b", ["space"]) == 3 and [c["value"] for c in d["conditions"]] == ["ORDER", ["a", "b"]]
    keep = {"conditions": [{"type": "space", "value": None}]}
    assert _trim(keep, "קוד והרווח אחריו", ["רווח"]) == 0 and _trim(keep, "ORDER", []) == 0      # asked for / no words loaded
    assert _trim(keep, "spaceship", ["space"]) == 1                                              # a word, not a part of one
    bad = r"yes\s*(?:no|maybe)"
    assert _rejected(bad, 'only "yes", "no" or "maybe"', ["or"]) == ["yes", "no", "maybe"]
    assert _rejected(bad, '"yes" or "no"', []) == [] and _rejected(bad, '"yes" or "no"', ["or"]) == ["yes", "no"]


def test_rerank_client(monkeypatch):
    import httpx
    from app.models import RR_BATCH, RR_MAX_LENGTH, Reranker, RerankError

    class Tok:
        def encode(self, t, add_special_tokens=False):
            return [ord(c) for c in t]

        def __call__(self, ts, **k):
            return {"input_ids": [self.encode(t) for t in ts]}
    sent = []

    def handler(req):
        b = json.loads(req.content)
        sent.append(b)
        return httpx.Response(200, json={"data": [{"index": i, "probs": [0.0, len(x) / 10000]} for i, x in enumerate(b["input"])][::-1]})
    r = Reranker(Tok(), "http://rerank")
    r.http = httpx.Client(base_url="http://rerank", transport=httpx.MockTransport(handler))
    docs = ["d" * (i + 1) for i in range(RR_BATCH + 2)] + ["x" * 5000]
    s = r.score("q", docs)
    assert len(s) == len(docs) and s[:-1] == sorted(s[:-1]) and [len(b["input"]) for b in sent] == [RR_BATCH, 3]
    assert max(len(x) for b in sent for x in b["input"]) == RR_MAX_LENGTH and sent[0]["input"][0][-len(r.suf):] == r.suf
    r.http = httpx.Client(base_url="http://rerank", transport=httpx.MockTransport(lambda q: httpx.Response(500)))
    with pytest.raises(RerankError):
        r.score("q", ["d"])


def test_rerank_down(env, monkeypatch):
    from app.models import RerankError

    def down(q, docs):
        raise RerankError("down")
    monkeypatch.setattr(env.models, "score", down)
    env.models.up = False
    r = env.ask(question="How do I publish a scenario?")
    assert r.status_code == 503 and r.json()["detail"] == "rerank_unavailable"
    assert env.get("/health").status_code == 503 and env.get("/health").json()["llm"] is True
    assert env.post("/regex", json={"text": "exactly ORDER- and 5 digits"}).status_code == 200


def test_compose_matches_config():
    yaml = pytest.importorskip("yaml")
    root = Path(__file__).resolve().parents[2]
    if not (root / "docker-compose.yml").is_file():
        pytest.skip("no compose next to rag-api")
    cmd = yaml.safe_load((root / "docker-compose.yml").read_text())["services"]["rerank"]["command"]
    rr = json.loads(settings.CONFIG_PATH.read_text(encoding="utf-8"))["models"]["rerank"]
    assert cmd[cmd.index("--revision") + 1] == rr["revision"] and cmd[cmd.index("--model") + 1] == rr["repo"]
    assert cmd[cmd.index("--quantization") + 1] == rr["quantization"]


def wiz(c, **k):
    r = c.post("/wizard", json=k)
    assert r.status_code == 200, r.text
    return r.json()


def walk(c, r, answers):
    for qid, a in answers:
        assert r["wizard"]["question"]["qid"] == qid, r["wizard"]["question"]
        r = wiz(c, state=r["wizard"]["state"], answer=a)
    return r


def guide_scenario():
    """The complete example of chapter 05."""
    return next(s for s in map(json.loads, re.findall(r"```json\n(.*?)```", (GUIDE / "05-scenarios.md").read_text(encoding="utf-8"), re.S)) if s.get("fileName") == "Billing menu")


def test_wizard_from_table(env):
    r = wiz(env, lang="he")
    assert r["type"] == "wizard" and r["language"] == "he" and r["wizard"]["question"]["qid"] == "name" and r["steps"] == []
    assert wiz(env, record=True)["wizard"]["question"]["qid"] == "record" and wiz(env, lang="xx")["language"] == "en"
    r = walk(env, r, [("name", "חדש"), ("event", "trigger"), ("interval", "default"), ("expect_type", "text"), ("text_match", "contain"), ("text_value", "שלום"),
                      ("advanced", "no"), ("send_kind", "input")])
    assert [(s["type"], s["text"], s["new"]) for s in r["steps"]] == [("text", "שלום", True)]
    r = walk(env, r, [("send_value", "היי"), ("send_pause", "none"), ("expect_type", "done")])
    assert r["type"] == "json" and r["json"]["fileName"] == "חדש" and not r["json_errors"] and r["actions"][0]["id"] == "apply_json"
    assert all(x["question"] == "(wizard)" and "שלום" not in json.dumps(x, ensure_ascii=False) for x in env.logged)


def test_wizard_from_designer(env):
    sc = guide_scenario()
    r = wiz(env, scenario=sc, lang="he")
    assert r["wizard"]["question"]["qid"] == "expect_type" and r["message_vars"] == {"n": 4} and "4" in r["message"]          # last step is SEND
    assert [s["text"] for s in r["steps"]] == ["Main menu", "Billing", "order number", "12345"] and not any(s["new"] for s in r["steps"])
    done = walk(env, r, [("expect_type", "done")])
    assert done["json"] == sc                                                             # nothing added = nothing changed
    r = walk(env, r, [("expect_type", "menu"), ("menu_value", "More?"), ("menu_items", "Yes, No"), ("advanced", "no"), ("send_kind", "menu_select"),
                      ("menu_pick", "no"), ("send_pause", "5s"), ("expect_type", "done")])
    j = r["json"]
    assert j["canvas"][:4] == sc["canvas"] and [s["type"] for s in j["canvas"][4:]] == ["menu", "menu_select"] and not r["json_errors"]
    assert j["arrowData"] == {**sc["arrowData"], "5": {"type": "time", "mins": 0, "secs": 5}} and j["metadata"] == sc["metadata"]


def test_wizard_after_expect(env):
    sc = guide_scenario()
    sc["canvas"] = sc["canvas"][:1]                                                       # ends with a menu; arrow 2 has no step any more
    r = wiz(env, scenario=sc)
    assert [o["id"] for o in r["wizard"]["question"]["options"]] == ["menu_select", "done"]
    r = walk(env, r, [("send_kind", "menu_select"), ("menu_pick", "support"), ("send_pause", "none"), ("expect_type", "done")])
    assert r["json"]["canvas"][1]["menuText"] == "Support" and r["json"]["arrowData"] == {} and not r["json_errors"]
    half = {"fileName": "x", "eventType": "trigger", "canvas": [{"id": "s2", "side": "expect", "type": "menu", "value": "Hi", "items": [{"id": "", "name": ""}]}]}
    r = wiz(env, scenario=half)                                                           # half filled: nothing to pick
    assert [o["id"] for o in r["wizard"]["question"]["options"]] == ["input", "done"]
    r = walk(env, r, [("send_kind", "input"), ("send_value", "1"), ("send_pause", "none"), ("expect_type", "text"), ("text_match", "any"), ("text_value", "x"),
                      ("advanced", "no"), ("send_kind", "done")])
    ids = [s["id"] for s in r["json"]["canvas"]]
    assert len(set(ids)) == 3 and r["json"]["canvas"][0] == half["canvas"][0]
    code = {"fileName": "x", "canvas": [{"id": "1", "side": "expect", "type": "card_expect", "code": "return true"}]}
    r = wiz(env, scenario=code)
    assert r["wizard"]["question"]["options"][0]["id"] == "card_sender" and r["steps"][0]["key"] is None


def test_wizard_empty_design_and_bad_input(env):
    q = lambda sc: wiz(env, scenario=sc)["wizard"]["question"]["qid"]
    assert q({"fileName": "A", "eventType": "trigger", "interval": {"mins": 3, "secs": 0}, "canvas": []}) == "expect_type"
    assert q({"fileName": "A", "eventType": "scheduler", "interval": {"mins": 3, "secs": 0}, "canvas": []}) == "first_send"
    assert q({"canvas": []}) == "name"
    old = {"fileName": "A", "eventType": "trigger", "canvas": [{"id": "1", "side": "expect", "type": "text"}]}                 # already missing value
    r = walk(env, wiz(env, scenario=old), [("send_kind", "done")])
    assert not r["json_errors"] and any("missing" in w for w in r["json_warnings"])
    for sc in ({"canvas": "x"}, {"canvas": [1]}, {"canvas": [{"id": "1"}]}, {"canvas": [], "arrowData": []}):
        assert env.post("/wizard", json={"scenario": sc}).status_code == 422
    assert env.post("/wizard", json={"state": {"v": 1}, "answer": "x"}).status_code == 400
    assert env.post("/wizard", json={"state": {"v": 1}, "scenario": {}}).status_code == 422


def test_bench_rerank():
    from app.bench_rerank import run

    class Slow:
        calls = 0

        def score(self, q, docs):
            Slow.calls += 1
            assert len(docs) == 24
            time.sleep(0.01)
    r = run(Slow(), [str(i) for i in range(50)], levels=(1, 4), rounds=2)
    assert set(r) == {1, 4} and all(0.01 <= med <= top for med, top in r.values()) and Slow.calls == 2 * (1 + 2 + 8)
