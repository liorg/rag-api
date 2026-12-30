"""The scenario wizard (notebook cell 50). The code builds the JSON; the model is used only for "by a pattern" (Regex AI).
No session: the state goes back to the client and returns with the next answer."""
import json
import re

from . import scenario_json as sj

EXPECT_OPTS = [("text", "guideWizTypeText"), ("menu", "guideWizTypeMenu"), ("buttons", "guideWizTypeButtons"),
               ("sms_expect", "guideWizTypeSms"), ("mail_expect", "guideWizTypeMail"), ("agent_transfer", "guideWizTypeAgent")]
PAIRS = {"text": [("input", "guideWizSendText"), ("card_sender", "guideWizSendCode")], "menu": [("menu_select", "guideWizSendMenu")],
         "buttons": [("button_select", "guideWizSendButton")], "sms_expect": [("sms_input", "guideWizSendSms")],
         "mail_expect": [("mail_input", "guideWizSendMail")], "agent_transfer": [("agent_send_back", "guideWizSendAgent")],
         "card_expect": [("card_sender", "guideWizSendCode")]}          # card_expect: only in a scenario that came from the designer
LABELS = {**dict(EXPECT_OPTS), **{t: k for opts in PAIRS.values() for t, k in opts}}
FAIL = {"skip": "guideWizFailSkip", "retry": "guideWizFailRetry", "stop": "guideWizFailStop"}
MATCH = {"exact": "guideWizMatchExact", "contain": "guideWizMatchContain", "pattern": "guideWizMatchPattern", "any": "guideWizMatchAny"}
KIND = {"human": "guideWizAgentHuman", "ai": "guideWizAgentAi", "unknown": "guideWizAgentUnknown"}
CAP = {"6": "guideWizCapture6", "4": "guideWizCapture4", "33": "guideWizCapture33"}
CODE_CARD = ('export default async function (payload: ScenarioPayload) {\n  // TODO: finish in the designer\n'
             '  return { success: true, selectedValue: "" };\n}')
# questions that only show a text and wait for one: qid → key
TEXTS = {"name": "guideWizName", "first_send": "guideWizFirstSend", "menu_value": "guideWizMenuValue", "menu_items": "guideWizMenuItems",
         "buttons_header": "guideWizButtonsHeader", "buttons_items": "guideWizButtonsItems", "agent_format": "guideWizAgentFormatText",
         "send_value": "guideWizSendValue", "agent_reply": "guideWizAgentReply"}


class BadScenario(ValueError):
    """The scenario that came from the designer cannot be read."""


class BadState(ValueError):
    """The client sent back a state that this version did not produce."""


def _picks(step, key):
    """The items / buttons of a step that can be chosen: a step from the designer may still be half filled."""
    return [i for i in step.get(key) or [] if isinstance(i, dict) and i.get("id") and i.get("name")]


class WizardValues:
    """Option values read from the guide on every load."""

    def __init__(self, g):
        R = g.rules

        def vals(section, key):
            m = re.search(r"`" + re.escape(key) + r"`\s+is\s+((?:`[^`]+`[,\s]*(?:or\s+)?)+)", section)
            return sj.ticks(m.group(1)) if m else []
        step = lambda t: g.section(sj.F06, f"JSON of the {R.names[t]} step ({R.side[t].upper()}, {t})")
        self.text_match = vals(step("text"), "matchMode")
        menu = vals(step("menu"), "matchMode")
        self.on_failure = vals(g.section(sj.F06, "Keys every step has"), "action")
        self.agent_kind, self.agent_match = vals(step("agent_transfer"), "agentKind"), vals(step("agent_transfer"), "match.mode")
        self.capture = sorted(m for k, m in R.ready if k == "sms_mail")
        s = re.search(r"Wait between steps\*\*, with presets — ([^\n]+)", g.files[sj.F05])
        self.interval = re.findall(r"\d+[sm]", s.group(1)) if s else ["1s", "5s", "10s", "30s", "1m", "3m", "5m"]
        if not ({"exact", "contain", "pattern", "any"} <= set(self.text_match) and set(FAIL) <= set(self.on_failure)
                and set(KIND) <= set(self.agent_kind) and {"any", "format"} <= set(self.agent_match) and menu):
            raise ValueError("06: the wizard's option values could not be read")
        self.menu_match = "contains" if "contains" in menu else menu[0]


def _dur(t):
    t = str(t).strip().lower().replace(" ", "")
    if re.fullmatch(r"\d+", t):
        return {"mins": int(t) // 60, "secs": int(t) % 60}
    m = re.fullmatch(r"(?:(\d+)m(?:in)?)?(?:(\d+)s(?:ec)?)?", t)
    if not m or not (m.group(1) or m.group(2)):
        return None
    return {"mins": int(m.group(1) or 0), "secs": int(m.group(2) or 0)}


def _items(t, limit=None):
    out, taken = [], set()
    for name in [x.strip() for x in re.split(r"[\n,،;]+", str(t)) if x.strip()][:limit]:
        base = s = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") or "item"
        n = 2
        while s in taken:
            s, n = f"{base}_{n}", n + 1
        taken.add(s)
        out.append({"id": s, "name": name, "description": ""})
    return out


class Wizard:
    def __init__(self, cfg, llm, terms, message, regex_ai):
        w = cfg["wizard"]
        self.starts = [re.compile(p, re.I) for p in w["detect"]["patterns"]]
        self.max_words, self.pattern_system = w["detect"]["max_words"], w["pattern"]["system"]
        self.via_regex_ai = w["pattern"].get("via") == "regex_ai"
        self.llm, self.terms, self.message, self.regex_ai = llm, terms, message, regex_ai

    def is_request(self, q):
        """A short command. Not a question, and (checked by the caller) not a full JSON request."""
        return "?" not in q and len(q.split()) <= self.max_words and any(p.search(q) for p in self.starts)

    def open(self, g, lang="en", scenario=None, record=False):
        """Starts without a typed command. scenario = the designer's JSON: the wizard goes on from its last step.
        The steps that are there are never changed, only added to."""
        sc = json.loads(json.dumps(scenario or {}))
        cv = sc.setdefault("canvas", [])
        if not isinstance(cv, list) or not all(isinstance(s, dict) and isinstance(s.get("type"), str) for s in cv):
            raise BadScenario("canvas must be a list of steps, each with a type")
        arrows = sc.get("arrowData")
        if arrows is not None and not isinstance(arrows, dict):
            raise BadScenario("arrowData must be an object")
        if arrows:                                       # an arrow left from a deleted step must not land on a new one
            sc["arrowData"] = {k: v for k, v in arrows.items() if str(k).isdigit() and int(k) < len(cv)}
        name = str(sc.get("fileName") or "").strip()
        if cv:
            last = cv[-1]["type"]
            Q = ([] if name else ["name"]) + ["send_kind" if g.rules.side.get(last, cv[-1].get("side")) == "expect" else "expect_type"]
        else:
            ev = sc.get("eventType")
            Q = (["record"] if record else [] if name else ["name"])
            if not record:
                Q += ([] if ev in ("trigger", "scheduler") else ["event"]) + ([] if sc.get("interval") else ["interval"])
                if ev in ("trigger", "scheduler"):
                    Q.append("first_send" if ev == "scheduler" else "expect_type")
            else:
                sc = {"canvas": []}
            sc.setdefault("eventType", "trigger")
        st = {"v": 1, "lang": lang, "queue": Q, "sc": sc, "warn": [], "from": len(cv)}
        return {"state": st, "question": self._question(g, st)}

    def steps(self, g, st):
        """What the scenario holds so far, for the window. n is the position in the canvas; new = added in this wizard."""
        out = []
        for n, s in enumerate(st["sc"]["canvas"]):
            t = s["type"]
            m = s.get("match")
            v = next((x for x in (s.get("value"), s.get("header"), s.get("menuText"), s.get("buttonText"), m.get("format") if isinstance(m, dict) else None)
                      if isinstance(x, str) and x.strip()), None)
            key = LABELS.get(t)
            out.append({"n": n, "side": g.rules.side.get(t, s.get("side")), "type": t, "key": key,
                        "label": self.terms.text(key, st["lang"]) if key else g.rules.names.get(t, t),
                        "text": v[:200] if v else None, "new": n >= st.get("from", 0)})
        return out

    def step(self, g, state=None, answer=None, lang="en"):
        if state is None:
            st = {"v": 1, "lang": lang, "queue": ["record"], "sc": {"fileName": "", "eventType": "trigger", "canvas": []}, "warn": []}
            return {"state": st, "question": self._question(g, st)}
        try:
            st = json.loads(json.dumps(state))
            if st.get("v") != 1 or not isinstance(st.get("lang"), str) or not isinstance(st["sc"]["canvas"], list):
                raise BadState("unknown wizard state")
            return self._advance(g, st, answer)
        except (KeyError, IndexError, TypeError, AttributeError, StopIteration) as e:
            raise BadState(f"wizard state does not fit: {type(e).__name__}") from e

    def _question(self, g, st):
        q, L, V = st["queue"][0], st["lang"], g.wizard
        cur, cv = st.get("cur") or {}, st["sc"]["canvas"]
        last = cv[-1] if cv else {}
        T = self.terms.text

        def ask(kind, key, opts=()):
            return {"qid": q, "key": key, "text": T(key, L), "input": kind, "options": [{"id": i, "key": k, "text": T(k, L)} for i, k in opts]}
        raw = lambda items: [{"id": i["id"], "key": None, "text": i["name"]} for i in items]
        pair = PAIRS.get((cur or last).get("type"))
        if not cur and (last.get("type"), bool(_picks(last, "items" if last.get("type") == "menu" else "buttons"))) in (("menu", False), ("buttons", False)):
            pair = None                                  # nothing to pick yet: answer with text
        if q in TEXTS:
            return ask("text", TEXTS[q])
        if q == "text_value":
            return ask("text", "guideWizPatternDesc" if cur.get("matchMode") == "pattern" else "guideWizTextValue")
        if q == "record":
            return ask("choice", "guideWizRecord", [("yes", "guideWizRecordYes"), ("no", "guideWizRecordNo")])
        if q == "event":
            return ask("choice", "guideWizEvent", [("trigger", "guideWizEventTrigger"), ("scheduler", "guideWizEventScheduler")])
        if q == "interval":
            d = ask("choice", "guideWizInterval", [("default", "guideWizDefault")])
            d["options"] += [{"id": x, "key": None, "text": x} for x in V.interval]
            return d
        if q == "expect_type":
            return ask("choice", "guideWizExpectType", EXPECT_OPTS + ([("done", "guideWizDone")] if cv else []))
        if q == "text_match":
            return ask("choice", "guideWizTextMatch", list(MATCH.items()))
        if q == "capture":
            return ask("choice", "guideWizCapture", [(m, k) for m, k in CAP.items() if m in V.capture] + [("other", "guideWizCaptureOther")])
        if q == "agent_kind":
            return ask("choice", "guideWizAgentKind", list(KIND.items()))
        if q == "agent_match":
            return ask("choice", "guideWizAgentMatch", [("any", "guideWizAgentAny"), ("format", "guideWizAgentFormat")])
        if q == "advanced":
            return ask("choice", "guideWizAdvanced", [("yes", "guideWizAdvancedYes"), ("no", "guideWizNo")])
        if q == "arrow_before":
            return ask("choice", "guideWizArrowBefore", [("none", "guideWizNothing"), ("wait_until", "guideWizWaitUntil")])
        if q == "on_failure":
            return ask("choice", "guideWizOnFailure", list(FAIL.items()))
        if q == "arrow_max":
            return ask("number", "guideWizArrowMax")
        if q == "retry_count":
            return ask("number", "guideWizRetryCount")
        if q == "ttl":
            return ask("text", "guideWizTtl", [("none", "guideWizTtlNone")])
        if q == "send_pause":
            return ask("text", "guideWizSendPause", [("none", "guideWizNoPause")])
        if q == "send_kind":
            return ask("choice", "guideWizSendKind", (pair or [("input", "guideWizSendText")]) + [("done", "guideWizDone")])
        if q == "menu_pick":
            return {**ask("choice", "guideWizMenuPick"), "options": raw(_picks(last, "items"))}
        if q == "button_pick":
            return {**ask("choice", "guideWizButtonPick"), "options": raw(_picks(last, "buttons"))}
        raise KeyError(q)

    def _commit(self, g, st):
        cv, cur = st["sc"]["canvas"], st.pop("cur")
        arrow = cur.pop("_arrow", None)
        if arrow:
            st["sc"].setdefault("arrowData", {})[str(len(cv))] = arrow
        n, ids = len(cv) + 1, {s.get("id") for s in cv}
        while f"s{n}" in ids:
            n += 1
        cv.append({"id": f"s{n}", "side": g.rules.side[cur["type"]], **cur})

    def _advance(self, g, st, a):
        before = json.loads(json.dumps(st))                 # a refused answer returns the state unchanged
        L, q, spec, R = st["lang"], st["queue"][0], self._question(g, st), g.rules

        def again(key):
            return {"state": before, "question": {**spec, "error": {"key": key, "text": self.terms.text(key, L)}}}
        if spec["input"] == "choice" and a not in [o["id"] for o in spec["options"]]:
            return again("guideWizBadChoice")
        a = "" if a is None else str(a).strip()
        if spec["input"] == "text" and not a:
            return again("guideWizEmpty")
        if spec["input"] == "number" and not re.fullmatch(r"\d+", a):
            return again("guideWizBadNumber")
        st["queue"].pop(0)
        Q, sc, cur = st["queue"], st["sc"], st.get("cur")

        if q == "record":
            if a == "yes":
                return {"state": st, "done": True, "result": {
                    "type": "recording", "message_key": "guideWizRecordGo", "message": self.terms.text("guideWizRecordGo", L),
                    "actions": g.ui_actions(["run-playback"])}}
            Q[:0] = ["name", "event", "interval"]
        elif q == "name":
            sc["fileName"] = a
        elif q == "event":
            sc["eventType"] = a
            Q.append("first_send" if a == "scheduler" else "expect_type")
        elif q == "interval":
            if a != "default":
                sc["interval"] = _dur(a)
        elif q == "first_send":
            st["cur"] = {"type": "input", "value": a}
            self._commit(g, st)
            st["warn"].append("guideWizWarnTemplate")
            Q.append("expect_type")
        elif q == "expect_type":
            if a == "done":
                return self._finish(g, st)
            st["cur"] = {"type": a}
            Q[:0] = {"text": ["text_match", "text_value"], "menu": ["menu_value", "menu_items"], "buttons": ["buttons_header", "buttons_items"],
                     "sms_expect": ["capture"], "mail_expect": ["capture"], "agent_transfer": ["agent_kind", "agent_match"]}[a] + ["advanced", "send_kind"]
        elif q == "text_match":
            cur["matchMode"] = a
        elif q == "text_value":
            cur["value"] = self._pattern(a) if cur.get("matchMode") == "pattern" else a
        elif q == "menu_value":
            cur.update(value=a, matchMode=g.wizard.menu_match)
        elif q == "menu_items":
            cur["items"] = _items(a)
            if not cur["items"]:
                return again("guideWizEmpty")
        elif q == "buttons_header":
            cur.update(header=a, matchMode="exact")
        elif q == "buttons_items":
            cur["buttons"] = _items(a, 3)
            if not cur["buttons"]:
                return again("guideWizEmpty")
        elif q == "capture":
            t = cur["type"]
            cur["senders"] = []
            if t == "mail_expect":
                cur["subjects"] = []
            cur["capture"] = {"mode": a if a != "other" else "format", "format": "", "regex": "",
                              **({"linkDomain": ""} if t == "mail_expect" else {}), "caseSensitive": False}
            if a in CAP:
                cur["compiled"] = {**R.around[t], **R.ready[("sms_mail", a)]}
            else:
                st["warn"].append("guideWizWarnCapture")
        elif q == "agent_kind":
            cur["agentKind"] = a
        elif q == "agent_match":
            if a == "any":
                cur["match"] = {"mode": "any", "format": "", "regex": ""}
                cur["compiled"] = dict(R.ready[("agent", "any")])
            else:
                Q.insert(0, "agent_format")
        elif q == "agent_format":
            if a.count("<?>") != 1:
                return again("guideWizNeedName")
            cur["match"] = {"mode": "format", "format": a, "regex": ""}
            cur["compiled"] = {"text_regex": sj.fmt_regex(a)}
        elif q == "advanced":
            if a == "yes":
                Q[:0] = ["arrow_before", "on_failure", "ttl"]
        elif q == "arrow_before":
            if a == "wait_until":
                Q.insert(0, "arrow_max")
        elif q == "arrow_max":
            cur["_arrow"] = {"type": "waitUntil", "maxSkips": int(a)}
        elif q == "on_failure":
            if a == "retry":
                Q.insert(0, "retry_count")
            elif a != "skip":
                cur["onFailure"] = {"action": a}
        elif q == "retry_count":
            cur["onFailure"] = {"action": "retry", "retryCount": int(a)}
        elif q == "ttl":
            if a != "none":
                cur["ttl"] = _dur(a)
                if not cur["ttl"]:
                    return again("guideWizBadTime")
        elif q == "send_kind":
            if cur:                                      # none: the EXPECT step was already in the scenario
                self._commit(g, st)
            if a == "done":
                return self._finish(g, st)
            st["cur"] = {"type": a}
            if a in ("sms_input", "mail_input"):
                st["cur"]["value"] = "{{payload.lastMessage.Value}}"
            if a == "card_sender":
                st["cur"]["code"] = CODE_CARD
                st["warn"].append("guideWizWarnCode")
            Q[:0] = {"input": ["send_value"], "menu_select": ["menu_pick"], "button_select": ["button_pick"],
                     "agent_send_back": ["agent_reply"]}.get(a, []) + ["send_pause", "_commit_send", "expect_type"]
        elif q in ("send_value", "agent_reply"):
            cur["value"] = a
        elif q in ("menu_pick", "button_pick"):
            lst, kid, ktx = ("items", "menuId", "menuText") if q == "menu_pick" else ("buttons", "buttonId", "buttonText")
            it = next(i for i in _picks(sc["canvas"][-1], lst) if i["id"] == a)
            cur[kid], cur[ktx] = it["id"], it["name"]
        elif q == "send_pause":
            if a != "none":
                d = _dur(a)
                if not d:
                    return again("guideWizBadTime")
                cur["_arrow"] = {"type": "time", **d}
        if Q and Q[0] == "_commit_send":
            Q.pop(0)
            self._commit(g, st)
        return {"state": st, "question": self._question(g, st)}

    def _pattern(self, desc):
        if self.via_regex_ai:
            r = self.regex_ai.generate(desc)["regex"]
            if r:
                return r                                    # else: the model writes the regex itself
        msgs = [{"role": "system", "content": self.pattern_system}, {"role": "user", "content": desc}]
        for _ in range(2):
            r = sj.unesc(re.sub(r"^\s*`+|`+\s*$", "", self.llm.chat(msgs, 120)).strip().strip('"'))
            try:
                re.compile(sj.py_rx(r))
                return r
            except re.error as e:
                msgs += [{"role": "assistant", "content": r},
                         {"role": "user", "content": f"Not a valid regular expression: {e}. Return a corrected one only."}]
        return r

    def _finish(self, g, st):
        L, T = st["lang"], self.terms.text
        had = st.get("from", 0)
        sc = st["sc"] if had else {k: v for k, v in st["sc"].items() if v not in ("", {}, None)}
        err, warn = sj.validate(g.rules, sc)
        if had:                                          # what was wrong before the wizard is a warning, not an error of the wizard
            old = sj.validate(g.rules, {**sc, "canvas": sc["canvas"][:had], "arrowData": {}})[0]
            warn, err = warn + [e for e in err if e in old], [e for e in err if e not in old]
        apply = [{"id": "apply_json", "type": "apply", "key": "guideWizApply", "text": T("guideWizApply", L)}] if "from" in st else []
        name = re.sub(r"[^\w\- ]+", "", sc.get("fileName") or "scenario").strip().replace(" ", "_") or "scenario"
        key, msg = self.message("json_invalid" if err else "json_draft", L)
        return {"state": st, "done": True, "result": {
            "type": "json", "json": sc, "json_errors": err, "json_warnings": warn, "message_key": key, "message": msg,
            "todo": [{"key": k, "text": T(k, L)} for k in dict.fromkeys(st["warn"])],
            "todo_title": {"key": "guideWizFinishDesigner", "text": T("guideWizFinishDesigner", L)},
            "actions": apply + [{"id": "copy_json", "type": "clipboard", "key": "guideWizCopy", "text": T("guideWizCopy", L)},
                        {"id": "download_json", "type": "download", "filename": f"{name}.json", "key": "guideWizDownload", "text": T("guideWizDownload", L)}]}}
