"""The one brain's turn: think, use tools, let the risk judge decide, keep the journal, speak as it comes.

    async for event in OneBrain(orch).turn("move everything between 9 and 9:45 fifteen minutes later"):
        ...   # {"type": "thinking"|"token"|"step"|"widget"|"final"|"journal", ...}

v2.0 (Nov 29): one brain per turn, chosen up front (auto = Claude, local when Claude can't be reached), and nothing
standing between her words and him. v1.0 to v1.3 held back sentences that "sounded like" a claim or a promise,
checked every finished answer with regexes and sent it back to be rewritten; that made long answers go silent,
repeated her speech up to three times and forced rewrites of answers that were right. Her honesty comes from her
instructions and her journal (the situation shows what she really did), not from a filter on her words.

Per step the backend gets the transcript and the tools; its words are spoken sentence by sentence as they come.
Each tool call goes through the risk judge: free and tell run, ask is not run (she asks in her own words and his
yes runs it next turn).
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from typing import AsyncIterator, Optional

from loguru import logger

import core.one as _one
from core.one import HIDDEN, cfg, journal, made, prompt, risk
from core.one.backends import BackendError, CloudBackend, LocalBackend, Step
from core.one.tools import LOOP_NAMES, LOOP_TOOLS, THINK_HARDER

CORE_LOCAL = ["web_search", "web_read", "get_datetime", "task_start", "task_status", "task_answer", "task_cancel",
              "remember_fact", "recall_memory", "what_i_did", "change_setting", "calculate", "note_write",
              "note_read"]
_SENT_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'\u201c(])")


def split_sentences(text: str) -> list[str]:
    """Sentences, without cutting '6 p.m. one' or 'e.g. this' in half."""
    return [x for x in _SENT_SPLIT.split((text or "").strip()) if x]


def no_dashes(text: str) -> str:
    """v1.2: he never wants em-dashes, in anything ('Done, sir \u2014 sent' -> 'Done, sir, sent')."""
    t = re.sub(r"\s*\u2014\s*", ", ", text or "")
    return re.sub(r",\s*([,.!?])", r"\1", t)


class _Words:
    """Her words, sentence by sentence as they stream: no markdown, no em-dashes, nothing held back."""

    def __init__(self):
        from voice.speech import SentenceChunker
        self.chunker = SentenceChunker()

    @staticmethod
    def _clean(sentences: list[str]) -> list[str]:
        from core import mind
        return [x for x in (no_dashes(mind.spoken(s)) for s in sentences) if x]

    def feed(self, text: str) -> list[str]:
        return self._clean(self.chunker.feed(text))

    def flush(self) -> list[str]:
        rest = self.chunker.flush()
        return self._clean([rest]) if rest else []


class OneBrain:
    def __init__(self, orch):
        self.orch = orch
        self.backend_override = None          # tests and the JARVIS run put a ScriptedBackend here
        self._local: Optional[LocalBackend] = None
        self._cloud: Optional[CloudBackend] = None
        self._tool_vecs: dict[str, object] = {}
        self.approved: set[str] = set()       # tools his yes covers this turn
        self.last_turn: Optional[dict] = None

    # ------------------------------------------------------------ backends
    def local(self) -> LocalBackend:
        c = cfg()
        from core.settings import local_cfg
        loc = local_cfg()
        want = c.get("local_model") or loc["decision_model"]
        if self._local is None or self._local.want != want:
            self._local = LocalBackend(loc["base_url"], want, c.get("local_fallback_model") or loc["decision_model"],
                                       think=bool(c.get("local_think", True)), num_ctx=int(c.get("local_ctx", 12288)),
                                       keep_alive=loc.get("keep_alive", "30m"),
                                       timeout_s=180.0)      # pure local may be slow; local_first has its own deadline
        return self._local

    def cloud(self) -> CloudBackend:
        c = cfg()
        if self._cloud is None or self._cloud.model != c["cloud_model"]:
            self._cloud = CloudBackend(c["cloud_model"], c.get("cloud_effort") or None)
        return self._cloud

    def plan(self) -> list:
        """The backends this turn may use, in order: the first answers; the next only when the first can't be
        reached at all (no key, budget used up, no network)."""
        if self.backend_override is not None:
            b = self.backend_override
            return list(b) if isinstance(b, (list, tuple)) else [b]
        choice = _one.backend_choice()        # through the module: the JARVIS run swaps it
        if choice == "local":
            return [self.local()]
        cloud_ok = self.cloud().available()
        if choice == "cloud":
            return [self.cloud()] if cloud_ok else [self.local()]
        return [self.cloud(), self.local()] if cloud_ok else [self.local()]

    # ------------------------------------------------------------ tools
    def _all_schemas(self) -> list[dict]:
        belt = self.orch.belt
        out = [t for t in belt.schemas if t["function"]["name"] not in HIDDEN]
        names = {t["function"]["name"] for t in out}
        out += [t for t in made.schemas() if t["function"]["name"] not in names]
        return out

    def _vecs(self, schemas: list[dict]) -> dict:
        missing = [t for t in schemas if t["function"]["name"] not in self._tool_vecs]
        cortex = getattr(self.orch, "cortex", None)
        if missing and cortex is not None and getattr(cortex, "embed", None):
            try:
                import numpy as np
                texts = [f"search_document: {t['function']['name'].replace('_', ' ')}: "
                         f"{t['function'].get('description', '')[:300]}" for t in missing]
                vecs = cortex.embed(texts) or []
                for t, v in zip(missing, vecs):
                    a = np.asarray(v, dtype=np.float32)
                    n = float(np.linalg.norm(a))
                    self._tool_vecs[t["function"]["name"]] = a / n if n else None
            except Exception as e:
                logger.debug(f"BRAIN: no tool embeddings ({e})")
        return self._tool_vecs

    def rank(self, need: str, schemas: list[dict], n: int, keep: Optional[list[str]] = None,
             qvec=None) -> list[dict]:
        from core.understand.retrieve import tool_words, words
        q = words(need)
        vecs = self._vecs(schemas) if qvec is not None else {}
        scored = []
        for i, t in enumerate(schemas):
            name = t["function"]["name"]
            s = 0.25 * len(q & tool_words(t))
            v = vecs.get(name)
            if v is not None and qvec is not None:
                try:
                    s += float((v * qvec).sum()) * 3
                except Exception:
                    pass
            if keep and name in keep:
                s += 100
            scored.append((s, -i, name))
        best = {name for _, _, name in sorted(scored, reverse=True)[:n]}
        return [t for t in schemas if t["function"]["name"] in best]

    def tools_for(self, kind: str, user_input: str, qvec=None, extra: Optional[set] = None) -> list[dict]:
        schemas = self._all_schemas()
        if kind == "cloud":
            out = schemas + LOOP_TOOLS + [THINK_HARDER]
            try:
                from core import browser as brw
                if brw.allowed():
                    out = out + [brw.ENTRY]
            except Exception:
                pass
            return out
        recent = sorted(self.orch._recent()) if hasattr(self.orch, "_recent") else []
        keep = CORE_LOCAL + recent + sorted(extra or ())
        picked = self.rank(user_input, schemas, int(cfg().get("local_tools", 22)) + len(keep), keep, qvec)
        slim = [{"type": "function", "function": {**t["function"],
                                                  "description": (t["function"].get("description") or "")[:300]}}
                for t in picked]
        return slim + LOOP_TOOLS

    # ------------------------------------------------------------ the turn
    async def turn(self, user_input: str, note: str = "", images: Optional[list] = None,
                   via: str = "voice", ran: Optional[list] = None) -> AsyncIterator[dict]:
        """ran: [(tool, args, out, why)] already done this turn (his yes ran them): journaled and in the context."""
        from core import mind
        orch = self.orch
        c = cfg()
        rec = journal.Turn(user_input, chat=getattr(orch, "chat_id", "") or "", via=via)
        ctx: dict = {}
        t_ready = time.time()
        try:
            orch._context(user_input, ctx)
        except Exception:
            ctx = {"facts": []}
        t_ctx = time.time()
        qvec = None
        try:
            qvec = orch.cortex.embed_query(user_input)
        except Exception:
            pass
        t_vec = time.time()
        situation = prompt.situation(orch, note)
        t_sit = time.time()
        if t_sit - t_ready > 0.6:          # v1.2: where the time goes before she starts thinking (lag hunting)
            logger.info(f"TIMING: ready to think after {t_sit - t_ready:.1f} s (memory {t_ctx - t_ready:.1f}, "
                        f"embedding {t_vec - t_ctx:.1f}, situation {t_sit - t_vec:.1f})")
        facts = mind.facts_text(ctx.get("facts"))
        head = f"<situation>\n{situation}\n</situation>\n"
        if facts:
            head += f"<what he told you before>\n{facts}\n</what he told you before>\n"
        prior = mind.build_messages(orch.history, user_input, "", "", int(c["history_turns"]))[:-1]
        transcript = [{"role": m["role"], "text": m["content"]} for m in prior]
        transcript.append({"role": "user", "text": head + user_input, "images": list(images or [])})
        gathered: list = []
        used: set[str] = set()
        for tool, a, out, why in ran or []:
            rec.step(tool, a, "ask", why, "approved", out)
            gathered.append((tool, out))
            used.add(tool)
        cost = 0.0
        plan = self.plan()
        answer = ""
        for i, backend in enumerate(plan):
            self._outcome = None
            async for ev in self._attempt(backend, transcript, gathered, used, rec, user_input, qvec):
                yield ev
            kind, value, spent = self._outcome or ("answer", "", 0.0)
            cost += spent
            if kind == "unreachable" and i + 1 < len(plan):
                rec.data["escalated"] = f"{getattr(backend, 'model', backend.kind)} unreachable: {value}"
                logger.info(f"BRAIN: Claude can't be reached ({value}); the local model answers this turn")
                continue
            answer = value if kind == "answer" else self._failed_line(getattr(backend, "kind", "local"), value)
            break
        if not answer:
            says = [o.get("say") for _, o in gathered if o.get("say")]
            answer = " ".join(dict.fromkeys(says)) or "I couldn't work that out, sir. Try me again?"
        orch._finish(user_input, answer, used)
        self.approved = set()
        data = rec.finish(answer, cost)
        self.last_turn = data
        yield {"type": "final", "text": answer, **({"replaced": True} if getattr(self, "_replaced", False) else {})}
        yield {"type": "journal", "turn": data["id"], "steps": len(data["steps"]), "brain": data["brain"],
               "escalated": data["escalated"], "cost_eur": data["cost_eur"]}

    async def _attempt(self, backend, transcript: list, gathered: list, used: set, rec, user_input: str,
                       qvec) -> AsyncIterator[dict]:
        """One backend's go at the turn. Sets self._outcome = (answer|unreachable, text|reason, cost)."""
        from core import mind
        from core.orchestrator_hybrid import creative
        c = cfg()
        kind = getattr(backend, "kind", "local")
        system = prompt.system(local=kind != "cloud", schemas=self._all_schemas() + LOOP_TOOLS)
        extra: set[str] = set()
        tools = self.tools_for("cloud" if kind == "cloud" else "local", user_input, qvec, extra)
        words = creative(user_input)
        loop = asyncio.get_running_loop()
        cost, model, effort = 0.0, None, None
        self._replaced = False
        self._spoke_any = False
        asked = False
        max_tokens = int(c["max_tokens"])
        mins = re.search(r"\b(\d{1,2})\s*(?:-\s*)?min(?:ute)?s?\b", user_input)
        if words:                                   # a story he asked for may be long
            minutes = min(25, int(mins.group(1))) if mins else 4
            max_tokens = max(max_tokens, min(16000, int(minutes * 140 * 1.45) + 1500))
        t0 = time.time()
        for step_no in range(int(c["max_steps"])):
            q: asyncio.Queue = asyncio.Queue()

            def on_text(t, q=q):
                loop.call_soon_threadsafe(q.put_nowait, ("text", t))

            def on_think(t, q=q):
                loop.call_soon_threadsafe(q.put_nowait, ("think", t))
            kw = {"max_tokens": max_tokens}
            if kind == "cloud":
                kw.update(model=model, effort=effort)
            call = asyncio.ensure_future(backend.step(system, transcript, tools, on_text, on_think,
                                                      text_only=asked, **kw))
            speech = _Words()
            fed = False

            def drain(what: str, t: str):
                nonlocal fed
                if what == "think":
                    return [{"type": "thinking", "text": t}]
                fed = True
                out = [{"type": "token", "text": sent + " "} for sent in speech.feed(t)]
                if out:
                    self._spoke_any = True
                return out
            try:
                while True:
                    getter = asyncio.ensure_future(q.get())
                    done, _ = await asyncio.wait({call, getter}, return_when=asyncio.FIRST_COMPLETED)
                    if getter in done:
                        for ev in drain(*getter.result()):
                            yield ev
                        continue
                    getter.cancel()
                    while not q.empty():
                        for ev in drain(*q.get_nowait()):
                            yield ev
                    res: Step = call.result()
                    if res.text and not fed:          # a backend that didn't stream: its words still get spoken
                        for ev in drain("text", res.text):
                            yield ev
                    break
            except BackendError as e:
                logger.warning(f"BRAIN: {kind} failed ({str(e)[:160]})")
                self._outcome = ("unreachable" if not self._spoke_any and not gathered else "answer",
                                 str(e)[:160] if not self._spoke_any and not gathered else
                                 self._failed_line(kind, str(e)), cost)
                return
            except Exception as e:
                from core.claude import ClaudeCut, line_trouble
                if isinstance(e, ClaudeCut) or line_trouble(e):
                    logger.warning(f"BRAIN: lost the line to Claude ({str(e)[:120]})")
                    if not self._spoke_any and not gathered:
                        self._outcome = ("unreachable", f"the line to Claude dropped ({type(e).__name__})", cost)
                        return
                    self._outcome = ("answer", "Sorry, sir, the line to Claude dropped. Ask me again and I'll finish "
                                               "that.", cost)
                    self._replaced = True
                    return
                raise
            cost += res.cost_eur
            rec.brain(kind, res.model)
            rec.think(res.thinking)
            transcript.append({"role": "assistant", "text": res.text, "thinking": res.thinking, "calls": res.calls,
                               "raw": res.raw, "backend": kind})
            for sent in speech.flush():
                self._spoke_any = True
                yield {"type": "token", "text": sent + " "}
            if not res.calls:
                text = no_dashes(mind.spoken(res.text))
                if not text:
                    says = [o.get("say") for _, o in gathered if o.get("say")]
                    if gathered:
                        text = " ".join(dict.fromkeys(says)) or "Done, sir."
                    else:
                        text = "Sorry, sir, I lost my words there. Say that again?"
                    self._replaced = True              # nothing of it was spoken yet: say this line
                logger.info(f"BRAIN: answered after {step_no + 1} step{'s' if step_no else ''} ({res.model}, "
                            f"{time.time() - t0:.1f} s)")
                self._outcome = ("answer", text, cost)
                return
            # ---- tool calls
            logger.info(f"BRAIN: step {step_no + 1}: {', '.join(x['name'] for x in res.calls)} ({res.model})")
            results = []
            for call_ in res.calls:
                entry = None
                async for ev in self._tool(call_, user_input, gathered, used, rec, extra, qvec):
                    if ev.get("type") == "_result":
                        entry = ev["entry"]
                        if ev.get("asked"):
                            asked = True
                        if ev.get("model"):
                            model, effort = ev["model"], ev.get("effort")
                        continue
                    yield ev
                if entry:
                    results.append(entry)
            if extra and kind != "cloud":
                tools = self.tools_for("local", user_input, qvec, extra)
            transcript.extend(results)
        says = [o.get("say") for _, o in gathered if o.get("say")]
        self._replaced = True
        self._outcome = ("answer", " ".join(dict.fromkeys(says)) or "I looked into it, sir, but I need another try.",
                         cost)

    @staticmethod
    def _failed_line(kind: str, why: str, spoke: bool = False) -> str:
        if kind == "local":
            return (f"My local brain isn't working right now, sir ({why[:90]}). Switch me to Claude in the settings, "
                    f"or check that Ollama is running.")
        return "I can't reach Claude right now, sir. Try again in a moment."

    # ------------------------------------------------------------ one tool call
    async def _tool(self, call: dict, user_input: str, gathered: list, used: set, rec, extra: set,
                    qvec) -> AsyncIterator[dict]:
        from core import mind
        orch, belt = self.orch, self.orch.belt
        name, args = call.get("name") or "", dict(call.get("input") or {})

        def result(text: str, error: bool = False, **more) -> dict:
            e = {"role": "tool", "id": call["id"], "name": name, "text": text, "is_error": error}
            if call.get("toolset_name"):
                e["toolset_name"] = call["toolset_name"]
            return {"type": "_result", "entry": {**e, **{k: v for k, v in more.items() if k == "images"}},
                    **{k: v for k, v in more.items() if k != "images"}}

        def step_ev(s: dict) -> dict:
            return {"type": "step", "data": {k: s.get(k) for k in ("id", "tool", "risk", "decision", "ok", "result",
                                                                   "changes", "why")} | {"undo": bool(s.get("undo"))}}
        if call.get("toolset_name") == "browser":
            from core import browser as brw
            res = await asyncio.to_thread(brw.result, {"id": call["id"], "name": name, "input": args,
                                                         "toolset_name": "browser"})
            used.add("browser")
            s = rec.step(f"browser:{name}", args, "free", "her own browser", "ran", {"result": str(res.get("content"))[:300]})
            yield step_ev(s)
            content = res.get("content")
            text = content if isinstance(content, str) else json.dumps(content, default=str)[:4000]
            ev = result(text, bool(res.get("is_error")))
            ev["entry"]["raw_content"] = content          # Nov 27: a browser result must keep its own blocks
            yield ev
            return
        if name == "think_harder":
            c = cfg()
            yield result("A stronger model answers from here on.", model=c["hard_model"], effort="medium")
            return
        if name == "find_tools":
            found = self.rank(str(args.get("need") or user_input), self._all_schemas(), 8, None, qvec)
            for t in found:
                extra.add(t["function"]["name"])
            yield result("Now available: " + "; ".join(f"{t['function']['name']}: "
                                                       f"{(t['function'].get('description') or '')[:120]}" for t in found))
            return
        if name == "undo":
            async for ev in self._undo(args, rec, call["id"]):
                yield ev
            return
        if name in ("make_skill", "run_skill") or name.startswith("skill_"):
            async for ev in self._skill(name, args, user_input, gathered, used, rec, call["id"]):
                yield ev
            return
        if name in HIDDEN or not belt.has(name):
            yield result(f"There's no tool called {name}. find_tools can look for one.", True)
            return
        args = await orch._fill(name, args, user_input)
        level, why = await asyncio.to_thread(risk.judge, name, args, belt, self.approved)
        if level == "ask":
            desc = belt.describe(name, args)
            orch.pending = {"tool": name, "args": args, "desc": desc, "ts": time.time(), "one": True, "why": why}
            s = rec.step(name, args, level, why, "asked")
            yield step_ev(s)
            yield result(f"NOT DONE YET: this needs his yes first, because {why}. In one short sentence of your own, "
                         f"say exactly what you'd do ({desc}) and ask whether you should. Then stop.", asked=True)
            return
        used.add(name)
        shown = False
        # v1.3: a slow tool (a task, the screen, a long search) says "one moment" if it takes over ~1.5 s and she
        # hasn't said anything yet this turn (Nov 28: 23 to 42 s of silence)
        async for ev in orch._run(name, args, gathered, ack=not getattr(self, "_spoke_any", False)):
            shown = shown or ev.get("type") == "widget"
            yield ev
        out = gathered[-1][1] if gathered else {}
        s = rec.step(name, args, level, why, "approved" if name in self.approved else "ran", out)
        yield step_ev(s)
        text = mind.tool_result_text(out, shown)
        if s.get("undo"):
            text += "\n(Done; it can be undone if he says so.)"
        img = out.get("_image")
        yield result(text, '"error"' in (out.get("result") or ""),
                     **({"images": [{"media_type": img["media_type"], "b64": img["b64"]}]} if img else {}))

    async def _undo(self, args: dict, rec, call_id: str = "") -> AsyncIterator[dict]:
        which = str(args.get("step") or "last").strip()
        step = journal.last_undoable() if which in ("", "last") else journal.find_step(which)[2]
        if not step:
            yield {"type": "_result", "entry": {"role": "tool", "id": call_id, "name": "undo",
                                                "text": "Nothing recent can be undone.", "is_error": True}}
            return
        out = await asyncio.to_thread(journal.undo, step["id"], self.orch.belt.execute)
        s = rec.step("undo", {"step": step["id"]}, "tell", "putting back what she changed", "ran" if out["ok"] else
                     "failed", {"result": json.dumps(out), "say": out.get("say")})
        yield {"type": "step", "data": {"id": s["id"], "tool": "undo", "risk": "tell", "decision": s["decision"],
                                        "ok": out["ok"], "result": out.get("say"), "changes": [], "undo": False}}
        yield {"type": "_result", "entry": {"role": "tool", "id": call_id, "name": "undo",
                                            "text": json.dumps(out), "is_error": not out["ok"]}}

    async def _skill(self, name: str, args: dict, user_input: str, gathered: list, used: set,
                     rec, call_id: str = "") -> AsyncIterator[dict]:
        belt = self.orch.belt

        def entry(text: str, err: bool = False) -> dict:
            return {"type": "_result", "entry": {"role": "tool", "id": call_id, "name": name, "text": text,
                                                 "is_error": err}}
        if name == "make_skill":
            sk = re.sub(r"[^a-z0-9_]", "_", str(args.get("name") or "").lower()).strip("_")[:40] or "my_skill"
            sk = re.sub(r"^skill_", "", sk) or "my_skill"
            if not sk[:1].isalpha():
                sk = "s_" + sk
            code = str(args.get("code") or "")
            out = await asyncio.to_thread(made.make, sk, str(args.get("purpose") or ""), code,
                                          args.get("parameters"), args.get("example_args"), belt.execute,
                                          belt.is_action, belt.has, list(args.get("replaces") or []))
            undo = None
            if out.get("ok"):                 # undo: this version aside, what it replaced back
                back = [r["archived"] for r in out.get("replaced") or [] if r.get("archived")]
                undo = ({"tool": "archive_my_skill", "args": {"bring_back_archived": out["archived"],
                                                              "also_bring_back": back},
                         "what": f"put skill_{sk} back to its previous version"} if out.get("archived") else
                        {"tool": "archive_my_skill", "args": {"name": sk, "also_bring_back": back},
                         "what": f"put skill_{sk} aside"})
            what = "updated" if out.get("archived") else "made"
            changes = [{"what": f"skill_{sk}", "before": "older version" if out.get("archived") else "(none)",
                        "after": out.get("purpose", "") or str(args.get("purpose") or "")[:120]}] if out.get("ok") else []
            changes += [{"what": f"skill_{r['name']}", "before": "in use", "after": "archived (replaced)"}
                        for r in out.get("replaced") or []]
            s = rec.step("make_skill", {"name": sk, "purpose": args.get("purpose", ""),
                                        "replaces": args.get("replaces") or []}, "tell",
                         f"{what} one of her own tools (its dry run only planned actions)",
                         "ran" if out.get("ok") else "failed",
                         {"result": json.dumps(out, default=str)[:3000], "changes": changes, "undo": undo})
            yield {"type": "step", "data": {"id": s["id"], "tool": "make_skill", "risk": "tell",
                                            "decision": s["decision"], "ok": out.get("ok"), "result": sk,
                                            "changes": changes, "undo": bool(undo)}}
            # v2.0: he sees what she built, and its code, in the window
            plan = "; ".join(f"{w['tool']}({', '.join(f'{k}={v}' for k, v in list(w['args'].items())[:4])})"
                             for w in (out.get("would") or [])[:12])
            yield {"type": "widget", "data": {
                "kind": "note", "title": f"Her tool: skill_{sk}" + (" (updated)" if out.get("archived") else ""),
                "text": (f"{args.get('purpose', '')}\n\n" + (f"Its dry run would: {plan}\n\n" if plan else "") +
                         ("" if out.get("ok") else "It didn't work yet: " + "; ".join(out.get("problems") or []) +
                          "\n\n") + code)[:6000]}}
            note = ("Dry run OK. Planned actions: " + json.dumps(out.get("would"), default=str)[:1500] +
                    f". Risk: {out.get('risk')} ({out.get('why')}). If that's what he asked, run_skill name={sk}."
                    if out.get("ok") else "It didn't work: " + "; ".join(out.get("problems") or [])[:1500] +
                    (" (the previous working version is still in use)." if out.get("kept") else "") +
                    " Fix the code and make_skill again with the SAME name.")
            if out.get("replaced"):
                note += " Archived (replaced): " + ", ".join(f"skill_{r['name']}" for r in out["replaced"]) + "."
            yield entry(note + f"\nDry-run value: {json.dumps(out.get('value'), default=str)[:1500]}", not out.get("ok"))
            return
        sk = str(args.get("name") or "") if name == "run_skill" else name[len("skill_"):]
        sargs = dict(args.get("args") or {}) if name == "run_skill" else dict(args)
        level, why = risk.judge("run_skill", {"name": sk, "args": sargs}, belt, self.approved)
        if level == "ask" and "run_skill" not in self.approved and name not in self.approved:
            self.orch.pending = {"tool": "run_skill", "args": {"name": sk, "args": sargs},
                                 "desc": f"run my skill {sk.replace('_', ' ')}", "ts": time.time(), "one": True}
            s = rec.step("run_skill", {"name": sk, "args": sargs}, level, why, "asked")
            yield {"type": "step", "data": {"id": s["id"], "tool": f"skill {sk}", "risk": level, "decision": "asked",
                                            "ok": None, "result": why, "changes": [], "undo": False}}
            yield entry(f"NOT DONE YET: it needs his yes because {why}. Ask him in one short sentence of your own.")
            return
        events: list = []

        def record(tool: str, a: dict, lvl: str, w: str, decision: str, out: dict) -> None:
            st = rec.step(tool, a, lvl, w, decision, out, inner=True)
            events.append({"type": "step", "data": {k: st.get(k) for k in ("id", "tool", "risk", "decision", "ok",
                                                                            "result", "changes", "why")}
                           | {"undo": bool(st.get("undo")), "inner": True}})
            if decision == "ran":
                gathered.append((tool, out))

        def judge(tool: str, a: dict):
            return risk.judge(tool, a, belt, self.approved)
        used.add(f"skill_{sk}")
        out = await asyncio.to_thread(made.run, sk, sargs, belt.execute, belt.is_action, belt.has, judge, record)
        for ev in events:
            yield ev
        s = rec.step(f"skill_{sk}", sargs, level, why, "ran" if out.get("ok") else "failed",
                     {"result": json.dumps({k: out.get(k) for k in ("ok", "value", "error")}, default=str)[:2000]})
        yield {"type": "step", "data": {"id": s["id"], "tool": f"skill {sk}", "risk": level, "decision": s["decision"],
                                        "ok": out.get("ok"), "result": str(out.get("value") or out.get("error"))[:300],
                                        "changes": [], "undo": False}}
        yield entry(json.dumps({k: out.get(k) for k in ("ok", "value", "error", "done")}, default=str)[:4000],
                    not out.get("ok"))
