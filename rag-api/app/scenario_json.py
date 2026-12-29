"""Scenario JSON v4 (notebook cell 48): choose step types → context per type → JSON → fixes in code → checks → up to 2 repairs.
The rules, step types, required keys and compiled blocks are read from the guide (05/06) on every load."""
import json
import logging
import re

from .llm import LLMError

log = logging.getLogger("rag.json")
F05, F06 = "05-scenarios.md", "06-components.md"
RULES_H, STRUCT_H = "Rules for generating a scenario JSON", "The JSON of a scenario"
EXTRA_HEADINGS = ("Keys every step has", "The compiled block", "When the reply is wrong", "Per-step timeout", "The arrows between steps")
SETTINGS = ("interval", "arrowData", "ttl", "onFailure")
AFTER = {"sms_expect": "sms_input", "mail_expect": "mail_input", "agent_transfer": "agent_send_back"}
AGENT_RE = r"\b(agent|transfer\w*|hand(?:s|ed)?[ -]?off|handoff|human)\b"


def ticks(s):
    return re.findall(r"`([^`]+)`", s)


def no_json(t):
    return re.sub(r"```json.*?```", "(example omitted)", t, flags=re.S)


class Rules:
    def __init__(self, g):
        md = [c for c in g.cat.values() if c["kind"] == "markdown" and c["path"] in (F05, F06)]
        head = lambda h: [c["id"] for c in md if c["heading"] == h]
        self.text = g.section(F05, RULES_H)
        m = re.search(r"`expect`:\s*(.+?)\.\s+`send`:\s*(.+?)\.\s", self.text, re.S)
        if not m:
            raise ValueError('05: "`expect`: … `send`: …" not found in the rules (rule 2) — the wording changed')
        self.side = {t: s for s, x in (("expect", m.group(1)), ("send", m.group(2))) for t in ticks(x)}
        self.required, table = {}, False
        for line in self.text.splitlines():
            cells = [c.strip() for c in line.strip().strip("|").split("|")] if line.strip().startswith("|") else None
            if not cells or len(cells) < 2:
                table = False
                continue
            if cells[0] == "Type" and cells[1].startswith("Required"):
                table = True
                continue
            if not table or set(cells[0]) <= set("-: "):
                continue
            groups = [ticks(p) for p in cells[1].split("—")[0].split(",")]
            for t in ticks(cells[0]):
                self.required[t] = [x for x in groups if x]
        self.rule = {int(n): re.sub(r"\s+", " ", t.replace("**", "")).strip()
                     for n, t in re.findall(r"^(\d+)\.\s+(.+?)(?=^\d+\.\s|\Z|^\|)", self.text, re.S | re.M)}
        ev = re.search(r"^\|\s*`eventType`\s*\|([^|]+)\|", g.section(F05, STRUCT_H), re.M)
        self.event_types = ticks(ev.group(1)) if ev else []
        if len(self.side) < 10 or not self.required or not self.event_types:
            raise ValueError("05: the scenario JSON rules could not be read")

        # context sections
        self.sections, self.names = {}, {}
        for c in md:
            m = re.match(r"^JSON of the (.+?) step \((EXPECT|SEND), (\w+)\)$", c["heading"])
            if m and m.group(3) in self.side:
                self.sections.setdefault(m.group(3), []).append(c["id"])
                self.names[m.group(3)] = m.group(1)
        self.fixed = [c["id"] for c in md if c["path"] == F05 and c["heading"] in (RULES_H, STRUCT_H)]
        self.steps = [c["id"] for c in md if c["path"] == F06 and (c["heading"].startswith("JSON of the") or c["heading"] in EXTRA_HEADINGS)]
        self.rules_ids = [i for i in self.fixed if g.cat[i]["heading"] == RULES_H]
        self.struct_ids = [i for i in self.fixed if g.cat[i]["heading"] == STRUCT_H]
        self.keys_ids, self.compiled_ids = head("Keys every step has"), head("The compiled block")
        self.setting_ids = {"onFailure": head("When the reply is wrong"), "ttl": head("Per-step timeout"),
                            "arrowData": head("The arrows between steps") + head("JSON of the arrows (arrowData)")}
        self.compiled_types = [t for t, gr in self.required.items() if any(a.startswith("compiled") for x in gr for a in x)]

        # what each type does (table of 06), and the ready compiled blocks
        by_name = {v.lower(): k for k, v in self.names.items()}
        self.desc = {}
        for nm, d in re.findall(r"^\|\s*\*\*[^\w*]*([^*|]+?)\*\*\s*\|\s*([^|]+?)\s*\|", g.files[F06], re.M):
            t = by_name.get(nm.strip().lower())
            if t:
                self.desc.setdefault(t, d.strip())
        cb = g.section(F06, "The compiled block")
        self.ready = {}
        for row in re.findall(r"^\|(.+)\|\s*$", cb, re.M):
            c = [x.strip() for x in row.split("|")]
            if len(c) < 4 or c[0] == "Step" or set(c[0]) <= set("-: "):
                continue
            p, rx = re.search(r"\(([^)]*)\)", c[1]), re.search(r'`(".*?")`', c[2])
            if not p or not rx:
                continue
            mode, kind = ticks(p.group(1))[-1], "agent" if c[0].lower().startswith("agent") else "sms_mail"
            self.ready[(kind, mode)] = {"text_regex": json.loads(rx.group(1)),
                                        **({"digits_only": c[3] in ("`true`", "true")} if kind == "sms_mail" else {})}

        def around(word):
            m = re.search(word + r" step[^`]*`([^`]+)`", cb)
            return json.loads("{" + m.group(1) + "}") if m else {}
        self.around = {"sms_expect": around("SMS"), "mail_expect": around("mail")}
        if not self.ready or not all(self.around.values()):
            raise ValueError('06: the table of "The compiled block" could not be read')


# ── checks ──
def _get(o, path):
    for p in path.split("."):
        if not isinstance(o, dict) or p not in o:
            return None
        o = o[p]
    return o


def validate(R, s):
    err, warn = [], []
    if not isinstance(s, dict):
        return ["the file is not one JSON object"], warn
    cv = s.get("canvas")
    if not isinstance(cv, list) or not cv:
        return ["canvas is missing or empty (rule 1)"], warn
    if "eventType" in s and s["eventType"] not in R.event_types:
        err.append(f"eventType must be one of {R.event_types}")
    ev, seen = s.get("eventType", "scheduler"), []
    for n, st in enumerate(cv):
        tag = f"step {n} ({st.get('type') if isinstance(st, dict) else '?'})"
        if not isinstance(st, dict):
            err.append(f"{tag}: not an object")
            continue
        for k in ("id", "side", "type"):
            if not st.get(k):
                err.append(f"{tag}: missing {k} (rule 1)")
        if st.get("id") in seen:
            err.append(f"{tag}: id {st['id']!r} is not unique (rule 1)")
        seen.append(st.get("id"))
        t = st.get("type")
        if not isinstance(t, str) or t not in R.side:
            err.append(f"{tag}: unknown type — allowed: {sorted(R.side)} (rule 2)")
            continue
        if st.get("side") != R.side[t]:
            err.append(f"{tag}: side must be {R.side[t]} (rule 2)")
        for g in R.required.get(t, []):
            if not any(_get(st, a) not in (None, "", []) for a in g):
                err.append(f"{tag}: missing {' or '.join(g)} (rule 8)")
        for sel, src_t, lst, kid, ktx in (("menu_select", "menu", "items", "menuId", "menuText"),
                                          ("button_select", "buttons", "buttons", "buttonId", "buttonText")):
            if t == sel:
                prev = next((p for p in reversed(cv[:n]) if isinstance(p, dict) and p.get("type") == src_t), None)
                opts = [(o.get("id"), o.get("name")) for o in (prev or {}).get(lst) or [] if isinstance(o, dict)]
                name = next((v for k, v in reversed(opts) if k == st.get(kid)), None)
                if prev is None:
                    err.append(f"{tag}: no {src_t} step above it to answer (rule 3)")
                elif st.get(kid) not in [k for k, _ in opts]:
                    err.append(f"{tag}: {kid} {st.get(kid)!r} is not in the {src_t} above (rule 3)")
                elif ktx in st and st[ktx] != name:
                    err.append(f"{tag}: {ktx} must be {name!r} (rule 3)")
    if ev == "trigger" and isinstance(cv[0], dict) and cv[0].get("side") != "expect":
        err.append("a trigger scenario starts with an EXPECT step (rule 5)")
    if ev == "scheduler":
        fi = next((st for st in cv if isinstance(st, dict) and st.get("type") == "input"), None)
        if fi is not None and not fi.get("templateId"):
            warn.append("templateId: " + R.rule.get(5, "the first input step must send a template") + " " + R.rule.get(6, ""))
    for k in (s.get("arrowData") or {}):
        if not str(k).isdigit() or not 1 <= int(k) < len(cv):
            err.append(f"arrowData key {k!r} must be the position of a step below an arrow (1..{len(cv) - 1})")
    return err, warn


_Q_RE = re.compile(r'["“”״]([^"“”״]{2,})["“”״]')
_EX_SKIP = ("text_regex", "from_regex", "subject_regex", "code", "id", "type", "side", "matchMode", "mode", "action", "eventType", "agentKind", "op")
_SHAPE = re.compile(r"\b(followed by|digits?|letters?|characters?|starts? with|ends? with|any number)\b", re.I)


def _strings(o, p=""):
    if isinstance(o, dict):
        for k, v in o.items():
            yield from _strings(v, f"{p}.{k}" if p else k)
    elif isinstance(o, list):
        for n, v in enumerate(o):
            yield from _strings(v, f"{p}[{n}]")
    elif isinstance(o, str):
        yield p, o


def _leaf(p):
    return p.split(".")[-1].split("[")[0]


def request_checks(q, q_en, obj):
    blob, err = " ".join(v for _, v in _strings(obj)).lower(), []
    for t in dict.fromkeys(_Q_RE.findall(q) + _Q_RE.findall(q_en)):
        w = [x for x in re.findall(r"[\w\-]+", t.lower()) if len(x) > 1]
        if w and sum(x not in blob for x in w) > max(0, len(w) > 2 and 1):
            err.append(f'the request\'s text "{t}" is not in the file')
    return err


def copied_checks(g, q, q_en, obj, ids):
    ex = set()
    for i in ids:
        for blk in re.findall(r"```json\s*(.+?)```", g.cat[i]["embedding_text"], re.S):
            try:
                o = json.loads(blk)
            except json.JSONDecodeError:
                continue
            ex |= {v for p, v in _strings(o) if len(v) >= 4 and "{{" not in v and _leaf(p) not in _EX_SKIP}
    req, err = (q + " " + q_en).lower(), []
    for p, v in _strings(obj):
        core = re.sub(r"\s+", " ", v.replace("<?>", "")).strip().lower()
        if v in ex and core not in req and _leaf(p) not in _EX_SKIP:
            err.append(f"{p}: {v!r} is copied from a guide example — take values only from the request, or leave the key out")
    return err


def py_rx(v):
    return re.sub(r"\(\?<(?![=!])", "(?P<", v)


def shape_checks(q, q_en, obj):
    err, quoted = [], [x.lower() for x in _Q_RE.findall(q) + _Q_RE.findall(q_en)]
    cv = obj.get("canvas") if isinstance(obj, dict) else None
    for n, st in enumerate(cv if isinstance(cv, list) else []):
        if not isinstance(st, dict):
            continue
        v = st.get("value")
        if st.get("type") == "text" and isinstance(v, str):
            if st.get("matchMode") == "pattern":
                try:
                    re.compile(py_rx(v))
                except re.error as e:
                    err.append(f"step {n} (text): value is not a valid regular expression ({e})")
                if " " in v and _SHAPE.search(v):
                    err.append(f"step {n} (text): in pattern mode value is the regular expression itself, not a description")
            elif _SHAPE.search(v) and not any(v.lower() in x for x in quoted):
                err.append(f'step {n} (text): "{v}" describes a shape — use matchMode "pattern" and write the regular expression in value')
        if st.get("type") == "card_sender":
            c = str(st.get("code", ""))
            if "return" not in c or not re.search(r"function|=>", c):
                err.append(f"step {n} (card_sender): code must be the whole function that returns the reply, as in the Code card section")
        cap = st.get("capture")
        if st.get("type") in ("sms_expect", "mail_expect") and not (cap if isinstance(cap, dict) else {}).get("mode"):
            err.append(f"step {n} ({st['type']}): capture.mode is missing — 6, 4, 33, format, regex")
    return err


# ── fixes in code ──
_OPT_KEYS = {"description": r"\bdescription\b", "endMessage": r"\bend(?:-of-call)?[ -]?message\b", "metadata": r"\bmetadata\b"}
_DEFAULT_CAPTURE = {"sms_expect": {"format": "", "regex": "", "caseSensitive": False},
                    "mail_expect": {"format": "", "regex": "", "linkDomain": "", "caseSensitive": False}}


def unesc(v):
    while isinstance(v, str) and "\\\\" in v:
        v = v.replace("\\\\", "\\")
    return v


def _req_name(q, q_en):
    for t in (q, q_en):
        m = (re.search(r'\b(?:named|called|titled)\s+["“”״]?([^"“”״.,:;\n]+?)["“”״]?(?=[.,:;\n]|\s+(?:that|which|with|where|in)\b|$)', t, re.I)
             or re.search(r'בשם\s+["“”״]?([A-Za-z0-9][^"“”״.,:;\n]*?)["“”״]?(?=[.,:;\n]|\s+[\u0590-\u05FF]|$)', t))
        if m:
            return m.group(1).strip()


def _req_capture(t):
    t = t.lower()
    if re.search(r"\b\d{3}-\d{3}\b|\b3\s*[+-]\s*3\b", t):
        return "33"
    if re.search(r"\b(?:4|four)[- ]digit|(?:4|ארבע)\s*ספרות", t):
        return "4"
    if re.search(r"\b(?:6|six)[- ]digit|(?:6|שש)\s*ספרות", t):
        return "6"


def fmt_regex(fmt):
    return r"\s+".join(r"(?<name>[^\n.,!?;:]+)" if tok == "<?>" else r".+?" if tok == "<_>" else re.escape(tok)
                       for tok in re.findall(r"<\?>|<_>|\S+", fmt))


def fix_scenario(R, obj, q, q_en):
    """Completes what the guide fixes and the model gets wrong. → what was changed."""
    if not isinstance(obj, dict) or not isinstance(obj.get("canvas"), list):
        return []
    fx, req = [], q + " " + q_en
    nm = _req_name(q, q_en)
    if nm and obj.get("fileName") != nm:
        fx.append(f"fileName → {nm!r}")
        obj["fileName"] = nm
    for k, rx in _OPT_KEYS.items():
        if k in obj and not re.search(rx, req, re.I):
            obj.pop(k)
            fx.append(f"- {k}")
    for k in ("arrowData", "interval", "metadata"):
        if k in obj and obj[k] in ({}, None, []):
            obj.pop(k)
            fx.append(f"- {k} (empty)")
    cv = obj["canvas"]
    if re.search(r"\bstop\b|\bעצור\b|לעצור", req, re.I) and not any(isinstance(st, dict) and st.get("onFailure") for st in cv):
        exp = [st for st in cv if isinstance(st, dict) and R.side.get(str(st.get("type"))) == "expect"]
        if len(exp) == 1:
            exp[0]["onFailure"] = {"action": "stop"}
            fx.append("onFailure = stop (from the request)")
    for n, st in enumerate(cv):
        if not isinstance(st, dict):
            continue
        t = st.get("type")
        if n and t == "input" and isinstance(cv[n - 1], dict) and cv[n - 1].get("type") in AFTER:
            st["type"] = t = AFTER[cv[n - 1]["type"]]
            st["side"] = R.side[t]
            fx.append(f"{n}: input → {t}")
            if t in ("sms_input", "mail_input") and "{{" not in str(st.get("value", "")):
                st["value"] = "{{payload.lastMessage.Value}}"
        v = st.get("value")
        if isinstance(v, str) and len(v) > 2 and v[0] + v[-1] in ('""', "“”", "״״", "''"):
            st["value"] = v[1:-1]
            fx.append(f"{n}.value: quotes removed")
        for k, v in list(st.items()):
            if (k.endswith("regex") or (k == "value" and st.get("matchMode") == "pattern")) and isinstance(v, str) and unesc(v) != v:
                st[k] = unesc(v)
                fx.append(f"{n}.{k}: \\\\ → \\")
        comp = st.get("compiled") if isinstance(st.get("compiled"), dict) else {}
        for k, v in list(comp.items()):
            if isinstance(v, str) and unesc(v) != v:
                comp[k] = unesc(v)
                fx.append(f"{n}.compiled.{k}: \\\\ → \\")
        if t in ("sms_expect", "mail_expect"):
            for k in (("senders",) if t == "sms_expect" else ("senders", "subjects")):
                if k not in st:
                    st[k] = []
                    fx.append(f"{n}.{k} = []")
            cap = {**_DEFAULT_CAPTURE[t], **(st["capture"] if isinstance(st.get("capture"), dict) else {})}
            if not cap.get("mode") and _req_capture(req):
                cap["mode"] = _req_capture(req)
                fx.append(f"{n}.capture.mode = {cap['mode']} (from the request)")
            if cap.get("mode") in ("4", "6", "33"):
                cap["format"] = cap["regex"] = ""
            st["capture"] = cap
            ready = R.ready.get(("sms_mail", str(cap.get("mode"))))
            if ready and not st["senders"] and not st.get("subjects"):
                new = {**R.around[t], **ready}
                if st.get("compiled") != new:
                    st["compiled"] = new
                    fx.append(f"{n}.compiled ← the guide's table ({cap['mode']})")
        if t == "agent_transfer" and isinstance(st.get("match"), dict):
            m = st["match"]
            if m.get("mode") == "any" and ("agent", "any") in R.ready:
                st["compiled"] = dict(R.ready[("agent", "any")])
                fx.append(f"{n}.compiled ← any")
            elif m.get("mode") == "format" and str(m.get("format", "")).count("<?>") == 1:
                rx = fmt_regex(m["format"])
                if comp.get("text_regex") != rx:
                    st["compiled"] = {"text_regex": rx}
                    fx.append(f"{n}.compiled ← format")
    return fx


def parse_json(t):
    t = re.sub(r"<think>.*?</think>", "", t or "", flags=re.S)
    t = re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$", "", t.strip())
    a, b = t.find("{"), t.rfind("}")
    if a < 0 or b <= a:
        return None, "no JSON object in the reply"
    try:
        return json.loads(t[a:b + 1]), None
    except json.JSONDecodeError as e:
        return None, f"invalid JSON: {e}"


class ScenarioJson:
    def __init__(self, cfg, llm, models):
        self.c, self.llm, self.m = cfg["json"], llm, models
        self.verb_rx = re.compile(r"\b(" + "|".join(map(re.escape, self.c["detect"]["verbs"])) + r")\b", re.I)

    def is_request(self, q, q_en=None):
        t = q_en or q
        return bool(re.search(r"\bjson\b", q + " " + t, re.I) and self.verb_rx.search(t))

    def _select(self, g, q, q_en):
        """The step types and settings the request needs. No examples in this prompt — the model copied them (nb 21)."""
        R = g.rules
        types = [{"type": t, "side": s, "name": R.names.get(t, t), **({"does": R.desc[t]} if t in R.desc else {})} for t, s in R.side.items()]
        user = {"request": q, **({"request_en": q_en} if q_en != q else {}), "rules": no_json(R.text), "step_types": types}
        obj, err = parse_json(self.llm.chat([{"role": "system", "content": self.c["prompts"]["select"]},
                                             {"role": "user", "content": json.dumps(user, ensure_ascii=False)}],
                                            self.c["llm"]["select_tokens"]))
        if err or not isinstance(obj, dict):
            return None
        raw = obj.get("steps")
        steps = [s for s in (raw if isinstance(raw, list) else []) if isinstance(s, dict) and isinstance(s.get("type"), str) and s["type"] in R.side]
        if not steps:
            return None
        if re.search(AGENT_RE, q_en, re.I) and not any(s["type"] == "agent_transfer" for s in steps):
            for s in steps:
                if s.get("side") == "expect" and s["type"] == "text" and re.search(AGENT_RE, str(s.get("holds", "")), re.I):
                    s["type"] = "agent_transfer"
                    break
        for n, s in enumerate(steps):
            if n and s["type"] == "input" and steps[n - 1]["type"] in AFTER:
                s["type"] = AFTER[steps[n - 1]["type"]]
            s["side"] = R.side[s["type"]]
        sett = [x for x in obj.get("settings") or [] if x in SETTINGS]
        sett += [k for k, rx in self.c["v4"]["settings_regex"].items() if k not in sett and re.search(rx, q_en, re.I)]
        ev = obj.get("eventType")
        return {"eventType": ev if ev in R.event_types else None, "steps": steps, "settings": sett}

    def _context(self, g, sel):
        R = g.rules
        ids = R.rules_ids + R.struct_ids + R.keys_ids
        for s in sel["steps"]:
            ids = ids + R.sections.get(s["type"], [])
        if any(s["type"] in R.compiled_types for s in sel["steps"]):
            ids = ids + R.compiled_ids
        for k in sel["settings"]:
            ids = ids + R.setting_ids.get(k, [])
        return list(dict.fromkeys(ids))

    def _context_fallback(self, g, q_en, ranked):
        """The selection failed → step sections by the reranker, plus 05/06 passages from the search."""
        R, c = g.rules, self.c["context_21"]
        sc = dict(zip(R.steps, self.m.score(q_en, [g.cat[i]["rerank_text"] for i in R.steps])))
        ids = R.fixed + sorted(R.steps, key=lambda i: -sc[i])[:c["step_k"]]
        for x in ranked:
            if len([i for i in ids if i not in R.fixed]) >= c["step_k"] + c["route_k"]:
                break
            if (g.chapter_any(x["id"]) or "") in c["route_chapters"] and ".md::" in x["id"] and x["id"] not in ids:
                ids.append(x["id"])
        keep, used = [], 0
        for i in ids:
            n = self.m.count_tokens(g.cat[i]["embedding_text"])
            if i in R.fixed or used + n <= c["budget_tokens"]:
                keep.append(i)
                used += n
        return keep

    def generate(self, g, q, q_en, ranked):
        R, lim = g.rules, self.c["llm"]
        sel = self._select(g, q, q_en)
        ids = self._context(g, sel) if sel else self._context_fallback(g, q_en, ranked)
        src = [{"label": f"S{k}", "id": i, "text": no_json(g.cat[i]["embedding_text"]) if i in R.struct_ids else g.cat[i]["embedding_text"]}
               for k, i in enumerate(ids, 1)]
        payload = {"request": q, **({"request_en": q_en} if q_en != q else {}), **(sel or {}), "sources": src}
        msgs = [{"role": "system", "content": self.c["prompts"]["system"]},
                {"role": "user", "content": json.dumps(payload, ensure_ascii=False)}]
        obj, err, warn, fixes, tries = None, [], [], [], []
        for n in range(lim["repairs"] + 1):
            try:
                raw = self.llm.chat(msgs, lim["max_tokens"])
            except LLMError as e:
                if n == 0:
                    raise
                log.warning("repair %d stopped, keeping the previous file: %s", n, e)     # e.g. over the context window
                break
            obj, perr = parse_json(raw)
            if perr:
                err, warn = [perr], []
            else:
                fixes = fix_scenario(R, obj, q, q_en)
                err, warn = validate(R, obj)
                err += request_checks(q, q_en, obj) + copied_checks(g, q, q_en, obj, ids) + shape_checks(q, q_en, obj)
            tries.append(len(err))
            if not err or n == lim["repairs"]:
                break
            hint = "\nIf a text from the request is missing, the step that holds it is missing — add it." if any("is not in the file" in e for e in err) else ""
            msgs += [{"role": "assistant", "content": raw},
                     {"role": "user", "content": "The file breaks these rules:\n- " + "\n- ".join(err) + hint + "\nReturn the whole corrected JSON object only."}]
        return {"json": obj, "json_errors": err, "json_warnings": warn, "json_tries": tries, "json_plan": sel, "json_fixes": fixes}, ids

    def note(self, q, obj, warn, lang_name):
        return self.llm.chat([{"role": "system", "content": self.c["prompts"]["note"].format(lang=lang_name)},
                              {"role": "user", "content": json.dumps({"request": q, "scenario": obj, "warnings": warn}, ensure_ascii=False)}], 200)
