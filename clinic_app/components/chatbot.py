# Copyright (c) 2026 Frances Angelica V. Tomales. All rights reserved.
# This source code is for educational/portfolio use only.
# Commercial use is strictly prohibited without written permission.
"""CardiCue Assistant - rules for what is certain, a free local AI (Ollama, no API key) for everything else.

UI + state only; the intent registry, RBAC gate, live queries, router and AI grounding live in `clinic_app/assistant.py`.

How a message is routed (see `assistant.answer`):
  RULES  navigation / forms / special actions, and live questions the engine fully understands -> instant, exact, role-checked.
  AI     open questions ("explain...", "how many patients are diabetic?", "which doctor is busiest?"), anything the rules only
         partly understand, and unknown text -> the local model, grounded on a role-filtered LIVE DATA block (`assistant.ai_context`).
Every answer and every button is re-checked against the signed-in user's role (AuthState). The conversation lives in state across
page redirects and in LocalStorage for at most 8 hours (patient data = sensitive: cleared on logout / user change / Clear / Delete).
Design follows NN/g "10 Guidelines for Designing Your Site's AI Chatbots" (capabilities up front, page-aware suggestion buttons after every
answer, progressive disclosure, no auto-scroll past a long answer, maximize, save/copy, voice) and Harvard HUIT AI guidance (AI output is
labelled, may be inaccurate, patient data stays local, user can delete the transcript).
"""
import asyncio
import json
import re
import threading
import time
from datetime import datetime
from typing import TypedDict

import reflex as rx

from .. import assistant as A
from .. import llm
from ..components.ui import ACCENT_SOLID, BLUE, BORDER, ICON_MUTED, MUTED, NAVY, SURFACE, SURFACE_ALT, TINT
from ..states.auth import AuthState
from ..states.context import PatientContextState as PC

MAX_MESSAGES = 50
RETENTION_SECONDS = 8 * 3600  # patient data: do not keep chats longer than one shift
PREVIEW_LINES = 7  # progressive disclosure: longer answers are collapsed behind "Show more"

# Enter sends, Shift+Enter = newline, Esc closes; mic button = browser speech-to-text (where supported).
CHAT_KEY_JS = """
document.addEventListener('keydown',function(e){
  var t=e.target; if(!t||t.id!=='cc-chat-input')return;
  if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing){e.preventDefault();setTimeout(function(){var b=document.getElementById('cc-chat-send');if(b&&!b.disabled)b.click();},70);}
  else if(e.key==='Escape'){var c=document.getElementById('cc-chat-close');if(c)c.click();}
},true);
window.ccVoice=function(){
  var SR=window.SpeechRecognition||window.webkitSpeechRecognition,btn=document.getElementById('cc-chat-mic'),ta=document.getElementById('cc-chat-input');
  if(!SR){alert('Voice input is not supported in this browser. Try Chrome or Edge.');return;}
  if(window.__ccRec){try{window.__ccRec.stop();}catch(e){}return;}
  var r=new SR();r.lang=document.documentElement.lang||'en-US';r.interimResults=true;r.continuous=false;window.__ccRec=r;
  var base=ta?ta.value:'';
  function put(v){if(!ta)return;var set=Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype,'value').set;set.call(ta,v);ta.dispatchEvent(new Event('input',{bubbles:true}));}
  r.onstart=function(){if(btn)btn.classList.add('cc-mic-on');};
  r.onresult=function(ev){var s='';for(var i=0;i<ev.results.length;i++)s+=ev.results[i][0].transcript;put((base?base+' ':'')+s);};
  r.onend=function(){window.__ccRec=null;if(btn)btn.classList.remove('cc-mic-on');if(ta)ta.focus();};
  r.onerror=function(){window.__ccRec=null;if(btn)btn.classList.remove('cc-mic-on');};
  r.start();
};
"""
# Window mode: 400x600 bottom-right. Maximized: fills ONLY the content area - below the 64px top bar, right of the 250px sidebar (desktop),
# so navigation stays reachable. The chat sits under dialogs / popovers / the quick-action modal so it never blocks them.
CHAT_CSS = """
.cc-chat{z-index:40;box-sizing:border-box;position:fixed}
.cc-win{right:24px;bottom:24px;width:min(400px,calc(100vw - 24px));height:min(600px,calc(100vh - 96px))}
.cc-full{top:64px;left:250px;right:0;bottom:0;width:auto;height:auto;border-radius:0 !important;border-width:1px 0 0 1px !important}
@media (max-width:1023px){.cc-full{left:0}}
.cc-full .cc-bar{padding-left:40px;padding-right:24px}
.cc-full .cc-col{padding-left:40px;padding-right:24px}
body:has(.rt-BaseDialogOverlay) .cc-chat,body:has(.rt-PopoverContent) .cc-chat,body:has(#cc-quick) .cc-chat{z-index:1 !important}
.cc-chips{display:flex;flex-wrap:wrap;gap:6px;overflow:hidden;box-sizing:border-box;max-height:34px;padding:8px 12px 2px 12px}
.cc-chips>button{flex:0 0 auto;white-space:nowrap}
.cc-full .cc-chips{padding-left:40px}
.cc-act{display:flex;flex-wrap:wrap;gap:6px;margin-top:8px}
.cc-mic-on{background:var(--red-9) !important;color:white !important}
@media print{.cc-chat{display:none !important}}
"""


class ChatAction(TypedDict):
    label: str
    icon: str
    href: str
    do: str
    arg: str


class ChatSegment(TypedDict):
    text: str
    is_match: str


class ChatMessage(TypedDict):
    idx: int
    role: str
    text: str
    time: str
    badge: str
    source: str  # rules | ai | info | ""
    actions: list[ChatAction]
    suggestions: list[str]
    feedback: str
    segments: list[ChatSegment]
    more: bool  # long answer that is currently collapsed
    long: bool  # long answer (shows Show less when expanded)
    last: bool  # newest assistant message (only it shows follow-up buttons)
    rateable: bool


def _make_msg(idx: int, role: str, text: str, time_str: str, badge: str = "", actions: list | None = None, source: str = "",
              suggestions: list | None = None, feedback: str = "", rateable: bool = False) -> ChatMessage:
    return {"idx": idx, "role": role, "text": text, "time": time_str, "badge": badge, "source": source,
            "actions": [{k: str(a.get(k, "")) for k in ("label", "icon", "href", "do", "arg")} for a in (actions or [])],
            "suggestions": [str(x) for x in (suggestions or [])], "feedback": feedback,
            "segments": [{"text": text, "is_match": "false"}], "more": False, "long": False, "last": False, "rateable": rateable}


def _compile_pattern(query: str):
    q = query.strip()
    if not q:
        return None
    try:
        return re.compile(q, re.IGNORECASE)
    except re.error:
        return re.compile(re.escape(q), re.IGNORECASE)


def _highlight(text: str, query: str, active: bool) -> list[ChatSegment]:
    pat = _compile_pattern(query) if active else None
    if pat is None:
        return [{"text": text, "is_match": "false"}]
    out: list[ChatSegment] = []
    pos = 0
    for m in pat.finditer(text):
        a, b = m.span()
        if a == b:
            continue
        if a > pos:
            out.append({"text": text[pos:a], "is_match": "false"})
        out.append({"text": text[a:b], "is_match": "true"})
        pos = b
    if pos < len(text):
        out.append({"text": text[pos:], "is_match": "false"})
    return out or [{"text": text, "is_match": "false"}]


def welcome_text(role: str, user: str, page: str, ai_on: bool) -> str:
    """First message: say what the assistant can and cannot do (NN/g #3), tailored to role and page."""
    first = (user or "").split(" ")[0]
    ai_line = ("explain things and answer open questions (e.g. 'how many patients are diabetic?') with the AI model running on this computer"
               if ai_on else "answer open questions once the local AI model is running (it is off right now - live data and navigation still work)")
    return (f"Hi{(' ' + first) if first else ''}! I'm the CardiCue Assistant. As {role or 'a user'} I can:\n"
            "• answer live questions about patients, appointments, billing and stock - only what your role may see\n"
            "• open any page and pre-fill forms (\"schedule appointment for Gio Tinan\")\n"
            f"• {ai_line}\n"
            "I can't change records or give diagnoses or treatment advice. Patient data stays on this computer; AI answers are marked and may be wrong - verify in the record."
            + (f"\nYou're on: {page}." if page else ""))


class ChatbotState(rx.State):
    open: bool = False
    messages: list[ChatMessage] = []
    input_text: str = ""
    search_query: str = ""
    search_index: int = 0
    typing: bool = False
    streaming: bool = False  # the AI answer is arriving (background task); keeps Stop visible and blocks a second send
    expanded: bool = False  # maximized: fills the content area (not the top bar / sidebar)
    ai_on: bool = False  # local AI (Ollama) reachable? shown in the header
    stop_requested: bool = False
    pending_text: str = ""
    role: str = ""
    username: str = ""
    full_name: str = ""
    expanded_msgs: list[int] = []  # indexes of long answers the user expanded
    # context memory (survives page redirects because the state lives in the session)
    last_topic: str = ""
    last_patient: str = ""
    last_route: str = ""
    last_method: str = ""
    _ai_job: dict = {}  # backend-only (never sent to the browser): hand-off from `respond` to the background `stream_ai`
    _ai_text: str = ""
    _restored_at: float = 0.0
    saved: str = rx.LocalStorage("", name="cc_chat_v3")  # {"u": username, "t": epoch, "m": [...]} - see RETENTION_SECONDS

    # ------------------------------------------------------------------ derived
    @rx.var
    def can_send(self) -> bool:
        return bool(self.input_text.strip()) and not self.typing and not self.streaming

    @rx.var
    def page_name(self) -> str:
        try:
            return A.page_label(self.router.page.path)
        except Exception:
            return ""

    @rx.var
    def chips(self) -> list[str]:
        try:
            path = self.router.page.path
        except Exception:
            path = "/dashboard"
        return A.page_chips(path, self.role, 8 if self.expanded else 4)

    @rx.var
    def status_line(self) -> str:
        who = self.role or "not signed in"
        if self.ai_on:
            return f"Live data + AI (local, on this computer) · {who}"
        return f"Live data only - AI model not running · {who}"

    @rx.var
    def matching_indices(self) -> list[int]:
        pat = _compile_pattern(self.search_query)
        if pat is None:
            return []
        return [int(m.get("idx", i)) for i, m in enumerate(self.messages) if isinstance(m, dict) and (pat.search(str(m.get("text", ""))) or pat.search(str(m.get("time", ""))))]

    @rx.var
    def active_match_idx(self) -> int:
        matches = self.matching_indices
        return matches[min(max(self.search_index, 0), len(matches) - 1)] if matches else -1

    @rx.var
    def active_match_text(self) -> str:
        if not self.search_query.strip():
            return ""
        n = len(self.matching_indices)
        return "0 matches" if n == 0 else f"{min(max(self.search_index, 0), n - 1) + 1} of {n}"

    @rx.var
    def display_messages(self) -> list[ChatMessage]:
        q, active = self.search_query.strip(), self.active_match_idx
        last_bot = max((int(m.get("idx", i)) for i, m in enumerate(self.messages) if isinstance(m, dict) and m.get("role") != "user"), default=-1)
        out: list[ChatMessage] = []
        for i, m in enumerate(self.messages):
            if not isinstance(m, dict):
                continue
            mid = int(m.get("idx", i))
            txt = str(m.get("text", ""))
            lines = txt.split("\n")
            is_long = m.get("role") != "user" and len(lines) > PREVIEW_LINES + 2
            collapsed = is_long and mid not in self.expanded_msgs and not q
            shown = "\n".join(lines[:PREVIEW_LINES]) + "\n…" if collapsed else txt
            out.append({"idx": mid, "role": str(m.get("role", "bot")), "text": txt, "time": str(m.get("time", "")), "badge": str(m.get("badge", "")),
                        "source": str(m.get("source", "")), "actions": m.get("actions") or [], "suggestions": m.get("suggestions") or [],
                        "feedback": str(m.get("feedback", "")), "segments": _highlight(shown, q, bool(q) and mid == active),
                        "more": collapsed, "long": is_long, "last": mid == last_bot and not self.typing and not self.streaming, "rateable": bool(m.get("rateable"))})
        return out

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _scroll():
        return rx.call_script("setTimeout(function(){var e=document.getElementById('cc-chat-scroll');if(e)e.scrollTop=e.scrollHeight;},90)")

    @staticmethod
    def _scroll_to_msg(i: int):
        return rx.call_script(f"setTimeout(function(){{var c=document.getElementById('cc-chat-scroll');var el=document.getElementById('cc-msg-{i}');if(c&&el){{c.scrollTop=Math.max(0,el.offsetTop-c.offsetTop-12);}}}},60)")

    def _persist(self):
        self.messages = self.messages[-MAX_MESSAGES:]
        try:
            keep = ("role", "text", "time", "badge", "actions", "source", "suggestions", "feedback", "rateable")
            self.saved = json.dumps({"u": self.username, "t": int(time.time()), "m": [{k: m.get(k) for k in keep} for m in self.messages]})
        except Exception:
            pass

    def _welcome(self) -> ChatMessage:
        try:
            page = A.page_label(self.router.page.path)
        except Exception:
            page = ""
        return _make_msg(0, "bot", welcome_text(self.role, self.full_name, page, self.ai_on), datetime.now().strftime("%H:%M"), "About this assistant", source="info")

    def _load_saved(self):
        """Restore the saved chat unless it is stale (> 8 h), belongs to another user, or is unreadable."""
        now = datetime.now().strftime("%H:%M")
        raw: list = []
        try:
            d = json.loads(self.saved or "{}")
            if isinstance(d, dict) and d.get("u") == self.username and time.time() - int(d.get("t", 0)) < RETENTION_SECONDS:
                raw = list(d.get("m") or [])[-MAX_MESSAGES:]
        except Exception:
            raw = []
        self.messages = [_make_msg(i, str(m.get("role", "bot")), str(m.get("text", "")), str(m.get("time", now)), str(m.get("badge", "")), m.get("actions") or [],
                                   str(m.get("source", "")), m.get("suggestions") or [], str(m.get("feedback", "")), bool(m.get("rateable")))
                         for i, m in enumerate(raw) if isinstance(m, dict)]
        if not self.messages:
            self.messages = [self._welcome()]
            self.saved = ""

    async def _auth(self):
        """-> (AuthState, signed_in). Re-validates the session token against the database on every call."""
        auth = await self.get_state(AuthState)
        ok = bool(auth.auth_token) and auth._load_session()
        self.role = auth.role if ok else ""
        # RBAC audit #7: every assistant lookup (Live queries, AI context, name resolution) must obey the same record-level rules as the
        # web UI. The ORM hook enforces them from these two context values, so re-assert them here instead of trusting whatever the
        # surrounding event left behind (a doctor's chat must never see patients outside their panel).
        from ..scope import DENY_ALL, scope_for, set_scope
        from ..tenancy import set_clinic
        set_clinic(auth.clinic_id if ok else None)
        set_scope(scope_for(auth.role, auth._physician_code) if ok else DENY_ALL)
        A.ACTOR.set(auth.username if ok else "")
        if ok:
            if self.username and self.username != auth.username:  # another person signed in on this browser: drop the previous chat
                self.messages, self.saved, self.last_topic, self.last_patient, self.last_route, self.last_method = [], "", "", "", "", ""
            self.username, self.full_name = auth.username, getattr(auth, "full_name", "") or ""
        else:  # signed out / expired: nothing from the previous session may stay on screen or in the browser
            if self.messages or self.saved:
                self.messages, self.saved, self.last_topic, self.last_patient, self.last_route, self.last_method = [], "", "", "", "", ""
            self.username = ""
        return auth, ok

    # ------------------------------------------------------------------ events
    @rx.event
    async def restore(self):
        """Always-mounted hook: bring the saved conversation back after a full reload. Throttled: it used to hit the DB (session check)
        and probe Ollama on EVERY page mount, which made each page change wait for it."""
        if self.messages and time.time() - self._restored_at < 60:
            return
        self._restored_at = time.time()
        _a, ok = await self._auth()
        if not self.messages and self.saved and ok:
            self._load_saved()
        if not self.messages and not self.saved:
            return
        # probe the local AI without holding up this event
        asyncio.get_running_loop().run_in_executor(None, llm.available)

    @rx.event
    async def toggle(self):
        self.open = not self.open
        if self.open:
            await self._auth()
            self.ai_on = await asyncio.to_thread(llm.available)
            if self.ai_on:
                asyncio.get_running_loop().run_in_executor(None, llm.warmup)  # fire-and-forget
            if not self.messages:
                self._load_saved()
            return [self._scroll(), rx.call_script("setTimeout(function(){var i=document.getElementById('cc-chat-input');if(i)i.focus();},140)")]
        self.search_query, self.search_index, self.expanded = "", 0, False
        return rx.call_script("setTimeout(function(){var b=document.getElementById('cc-chat-toggle');if(b)b.focus();},120)")

    @rx.event
    def toggle_expand(self):
        self.expanded = not self.expanded
        return self._scroll()

    @rx.event
    def toggle_more(self, idx: int):
        self.expanded_msgs = [i for i in self.expanded_msgs if i != idx] if idx in self.expanded_msgs else [*self.expanded_msgs, idx]

    @rx.event
    def rate(self, idx: int, val: str):
        """Thumbs up / down on an answer (kept with the chat; tells the user what to do when an answer was wrong)."""
        for i, m in enumerate(self.messages):
            if int(m.get("idx", i)) == idx:
                new = "" if m.get("feedback") == val else val
                self.messages[i] = {**m, "feedback": new}
                self._persist()
                if new == "down":
                    return rx.toast.info("Thanks. AI answers can be wrong - please check the record, or rephrase with a name or a date.")
                break

    @rx.event
    def stop(self):
        self.stop_requested = True

    @rx.event
    def set_input(self, v: str):
        self.input_text = v

    @rx.event
    def set_search(self, v: str):
        self.search_query, self.search_index = v, 0
        m = self.matching_indices
        if m:
            return self._scroll_to_msg(m[0])

    @rx.event
    def prev_match(self):
        m = self.matching_indices
        if m:
            self.search_index = (self.search_index - 1) % len(m)
            return self._scroll_to_msg(m[self.search_index])

    @rx.event
    def next_match(self):
        m = self.matching_indices
        if m:
            self.search_index = (self.search_index + 1) % len(m)
            return self._scroll_to_msg(m[self.search_index])

    @rx.event
    def scroll_top(self):
        return rx.call_script("setTimeout(function(){var e=document.getElementById('cc-chat-scroll');if(e)e.scrollTop=0;},50)")

    @rx.event
    def scroll_bottom(self):
        return self._scroll()

    @rx.event
    def save_chat(self):
        """Download the conversation as a text file (NN/g #9). The file says it contains patient data and AI output."""
        lines = ["CardiCue Assistant - conversation export", f"Exported {datetime.now().strftime('%Y-%m-%d %H:%M')} by {self.username} ({self.role})",
                 "CONFIDENTIAL: may contain patient information. Parts were written by an AI assistant and may be inaccurate - verify in the patient record.",
                 "Delete this file when it is no longer needed.", "-" * 60]
        for m in self.messages:
            who = "You" if m.get("role") == "user" else ("Assistant (AI)" if m.get("source") == "ai" else "Assistant")
            lines.append(f"[{m.get('time', '')}] {who}: {m.get('text', '')}")
            lines.append("")
        return rx.download(data="\n".join(lines), filename=f"cardicue-chat-{datetime.now().strftime('%Y%m%d-%H%M')}.txt")

    @rx.event
    def send(self):
        """Step 1: show the user's message + the thinking indicator at once; step 2 (`respond`) does the DB / AI work."""
        text = re.sub(r"[\x00-\x08\x0b-\x1f]", " ", self.input_text).strip()[:2000]
        if not text or self.typing or self.streaming:
            return
        now = datetime.now().strftime("%H:%M")
        self.messages.append(_make_msg(len(self.messages), "user", text, now))
        self.input_text, self.pending_text, self.typing, self.stop_requested = "", text, True, False
        self._persist()
        return [self._scroll(), ChatbotState.respond]

    @rx.event
    def send_text(self, text: str):
        self.input_text = text
        return ChatbotState.send()

    @rx.event
    async def respond(self):
        """Step 2 (short, holds the state lock only for the DB lookup): rules answer instantly; an AI answer is handed to
        `stream_ai`, a BACKGROUND task, so the lock is free while the model thinks and pages / toggles / modals stay instant."""
        text, now = self.pending_text, datetime.now().strftime("%H:%M")
        reply = None
        ok = True
        try:
            auth, ok = await self._auth()
            if not ok:
                reply = A.Reply("Your session has expired. Please sign in again to use live data.", [A.act("Sign in", "/login", "log-in")], route="/login", topic="")
            else:
                mem = {"last_topic": self.last_topic, "last_patient": self.last_patient, "last_route": self.last_route, "last_method": self.last_method}
                with rx.session() as s:
                    reply = A.answer(s, text, auth.role, mem)
                    ai_ready = bool(reply.escalate and llm.ENABLED and await asyncio.to_thread(llm.available))
                    if ai_ready:
                        ctx = A.ai_context(s, auth.role, text, mem, draft=reply.facts)
                        msgs = llm.build_messages(auth.role, text, [{"role": m.get("role"), "text": m.get("text")} for m in self.messages[:-1] if m.get("source") != "info"],
                                                  A.capabilities_text(auth.role), ctx)
                        rel = A.related_actions(s, auth.role, text, reply.patient)
                if reply.escalate and not ai_ready and reply.facts:
                    reply.text += "\n\n(I answered the part I understand. The rest of your question needs the AI model, which isn't running.)"
                if ai_ready:
                    self._ai_job = {"msgs": msgs, "rel": rel, "reply": reply, "idx": len(self.messages)}
                    self.stop_requested = False
                    yield [ChatbotState.stream_ai]
                    return
                mem = A.update_mem(mem, reply)
                self.last_topic, self.last_patient, self.last_route, self.last_method = mem.get("last_topic", ""), mem.get("last_patient", ""), mem.get("last_route", ""), mem.get("last_method", "")
        except Exception:
            reply = A.Reply("Sorry, something went wrong while looking that up. Please try again in a moment.")
            ok = False
        yield await self._deliver(reply, False, ok, now)

    @rx.event(background=True)
    async def stream_ai(self):
        """Runs OUTSIDE the state lock: only touches state briefly (`async with self`) to show the growing answer, so the rest of the
        app (navigation, toggles, modals, other chats) is never blocked by a slow local model. No DB access here (tenant context)."""
        async with self:
            job = dict(self._ai_job or {})
            idx = int(job.get("idx", len(self.messages)))
            msgs = list(job.get("msgs") or [])
        now = datetime.now().strftime("%H:%M")
        loop, q, cancel = asyncio.get_running_loop(), asyncio.Queue(), threading.Event()

        def _work():
            try:
                for piece in llm.stream(msgs):
                    if cancel.is_set():
                        break
                    loop.call_soon_threadsafe(q.put_nowait, piece)
            except Exception:
                pass
            finally:
                loop.call_soon_threadsafe(q.put_nowait, None)

        loop.run_in_executor(None, _work)
        acc, last, started, stopped = "", 0.0, False, False
        try:
            while True:
                piece = await q.get()
                if piece is None:
                    break
                acc += piece
                t = loop.time()
                if not started or t - last > 0.3:
                    async with self:
                        if self.stop_requested:
                            stopped = True
                        else:
                            m = _make_msg(idx, "bot", acc, now, "AI · local · verify", source="ai")
                            if not started:
                                self.messages.append(m)
                                self.typing, self.streaming = False, True
                            elif idx < len(self.messages):
                                self.messages[idx] = m
                    if stopped:
                        break
                    last = t
                    if not started:
                        started = True
                        yield self._scroll_to_msg(idx)  # NN/g #7: put the reader at the START of the new answer
        except Exception:
            pass
        finally:
            cancel.set()
        async with self:
            self._ai_text = acc
            if self.stop_requested:
                stopped = True
        yield ChatbotState.finish_ai

    @rx.event
    async def finish_ai(self):
        """Step 3 (short): swap the streamed draft for the final, humanized answer and run any redirect / action."""
        job, acc, now = dict(self._ai_job or {}), (self._ai_text or "").strip(), datetime.now().strftime("%H:%M")
        if not job:  # chat was deleted while the answer was being written
            self.typing = self.streaming = False
            return
        reply, rel, idx = job.get("reply"), job.get("rel") or [], int(job.get("idx", len(self.messages)))
        ok = True
        try:
            auth, ok = await self._auth()
            if idx < len(self.messages):
                self.messages = self.messages[:idx]  # drop the streamed draft; the final message is appended below
            if reply is None:
                reply = A.Reply("Sorry, something went wrong while looking that up. Please try again in a moment.")
            if acc:
                with rx.session() as s2:
                    clean = A.humanize_codes(s2, acc)
                sugg = [t for t in A.follow_ups(None, A.Reply("", topic="ai"), auth.role)]
                reply = A.Reply(clean + ("\n\n(Stopped.)" if self.stop_requested else ""), rel, badge="AI · local · verify", topic="ai", patient=reply.patient,
                                pname=reply.pname, suggestions=sugg, method=reply.method)
                used_ai = True
            else:
                used_ai = False
                if not reply.facts:
                    reply = A.Reply("The AI model didn't return an answer. Try rephrasing, or ask a live question such as 'appointments today'.", rel, badge="AI · local", topic="")
            mem = {"last_topic": self.last_topic, "last_patient": self.last_patient, "last_route": self.last_route, "last_method": self.last_method}
            mem = A.update_mem(mem, reply)
            self.last_topic, self.last_patient, self.last_route, self.last_method = mem.get("last_topic", ""), mem.get("last_patient", ""), mem.get("last_route", ""), mem.get("last_method", "")
        except Exception:
            reply, used_ai, ok = A.Reply("Sorry, something went wrong while looking that up. Please try again in a moment."), False, False
        self._ai_job, self._ai_text = {}, ""
        yield await self._deliver(reply, used_ai, ok, now)

    async def _deliver(self, reply, used_ai: bool, ok: bool, now: str) -> list:
        """Append the final bot message and return the follow-up events (patient drawer, redirect, special action, scroll)."""
        events: list = []
        src = "ai" if used_ai else ("info" if reply.topic in ("hello", "help") else "rules")
        long = len(reply.text.split("\n")) > PREVIEW_LINES + 2
        idx = len(self.messages)
        self.messages.append(_make_msg(idx, "bot", reply.text, now, reply.badge, reply.actions, src, reply.suggestions, rateable=(reply.topic not in ("hello", "help", "denied", ""))))
        self.typing, self.streaming, self.pending_text, self.stop_requested = False, False, "", False
        self._persist()
        if ok:
            if reply.patient and not reply.denied:
                events.append(PC.open_patient(reply.patient) if reply.open_patient else PC.refresh_patient(reply.patient))
            if reply.route:
                events.append(rx.redirect(reply.route))
            if reply.do:
                events.extend(await self._do(reply.do, reply.arg))
        elif reply.route:
            events.append(rx.redirect(reply.route))
        events.append(self._scroll_to_msg(idx) if (long or used_ai) else self._scroll())
        return events

    async def _do(self, do: str, arg: str) -> list:
        """Special (non-navigation) actions. Callers have already verified the session; permissions are re-checked here."""
        perm = A.DO_PERMS.get(do, "")
        if perm and not A.allowed(self.role, perm):
            return [rx.toast.error(f"Your role ({self.role}) can't do that ({perm}).")]
        if do == "patient":
            return [PC.open_patient(arg)] if arg else []
        if do == "theme":
            want = arg or "toggle"
            js = ("var h=document.documentElement,d=h.classList.contains('dark')||h.classList.contains('dark-theme');"
                  f"var want='{want}';if(want==='toggle'||((want==='dark')!==d)){{var b=document.getElementById('cc-theme-toggle');if(b)b.click();}}")
            return [rx.call_script(js)]
        if do == "password":
            return [AuthState.set_profile_open(True)]
        if do == "logout":
            return [AuthState.logout]
        if do == "restock":
            from ..states.pharmacy import RestockState
            return [RestockState.open_receive_new]
        if do == "docs":
            from ..states.dashboard import DashboardState
            return [DashboardState.set_docs_open(True)]
        if do in ("pdf_statement", "pdf_receipt", "pdf_rx"):
            return self._pdf(do, arg)
        return []

    def _pdf(self, do: str, patient: str) -> list:
        from sqlmodel import select
        from ..models import Consultation, Payment
        if not patient:
            return [rx.toast.warning("Tell me which patient first (e.g. 'statement for Gio Tinan').")]
        if do == "pdf_statement":
            from ..states.people import PatientState
            return [PC.refresh_patient(patient), PatientState.statement_pdf(patient)]
        with rx.session() as s:
            if do == "pdf_receipt":
                row = s.exec(select(Payment).where(Payment.patient_code == patient, Payment.status == "Paid").order_by(Payment.date.desc(), Payment.id.desc())).first()
                if not row:
                    return [rx.toast.info(f"{self._who(s, patient)} has no Paid payment yet, so there is no receipt to download.")]
                code = row.code
            else:
                row = s.exec(select(Consultation).where(Consultation.patient_code == patient).order_by(Consultation.date.desc(), Consultation.id.desc())).first()
                if not row:
                    return [rx.toast.info(f"{self._who(s, patient)} has no consultation yet, so there is no e-prescription to download.")]
                code = row.code
        if do == "pdf_receipt":
            from ..states.billing import PaymentState
            return [PaymentState.receipt_pdf(code)]
        from ..states.clinical import ConsultationState
        return [ConsultationState.prescription_pdf(code)]

    @staticmethod
    def _who(s, code: str) -> str:
        from sqlmodel import select
        from ..models import Patient
        p = s.exec(select(Patient).where(Patient.code == code)).first()
        return A.pt_line(p) if p else "This patient"

    @rx.event
    async def run_action(self, do: str, href: str, arg: str):
        """A button inside an assistant bubble. Session and permissions are re-checked at click time."""
        auth, ok = await self._auth()
        if not ok:
            return [rx.toast.error("Your session has expired. Please sign in again."), rx.redirect("/login")]
        if do == "noop":
            return rx.toast.info("OK, cancelled.")
        if do == "say":  # "which patient did you mean?" buttons: continue the original question with the chosen patient
            self.input_text = arg
            return ChatbotState.send()
        events: list = []
        need = A.route_perm(href) if href else ""
        if need and not A.allowed(auth.role, need):
            return rx.toast.error(f"Your role ({auth.role}) doesn't have permission for that page ({need}).")
        if href and do not in ("logout",):
            self.last_route = href
            events.append(rx.redirect(href))
        events.extend(await self._do(do, arg))
        if arg and do in ("patient",):
            self.last_patient = arg
        return events

    @rx.event
    def clear(self):
        """Delete the conversation (messages, browser copy) AND the topic / patient / route memory."""
        self.messages, self.input_text, self.pending_text = [], "", ""
        self.search_query, self.search_index, self.typing, self.expanded_msgs = "", 0, False, []
        self.stop_requested = True  # also stops a running AI answer
        self.streaming, self._ai_job, self._ai_text = False, {}, ""
        self.last_topic = self.last_patient = self.last_route = self.last_method = ""
        self.saved = ""
        self.messages = [self._welcome()]


# ====================================================================================================== UI
def _segment(seg: rx.Var[ChatSegment], is_user) -> rx.Component:
    return rx.el.span(seg["text"], style={
        "display": "inline", "color": rx.cond(is_user, "white", NAVY),
        "backgroundColor": rx.cond(seg["is_match"] == "true", "#fde047", "transparent"),
        "colorScheme": rx.cond(seg["is_match"] == "true", "light", "inherit"), "whiteSpace": "pre-wrap"})


def _action_btn(a: rx.Var[ChatAction]) -> rx.Component:
    return rx.button(rx.icon("arrow-right", size=13), a["label"], size="1", variant="soft", color_scheme="blue", cursor="pointer",
                     title=a["label"], aria_label=a["label"], on_click=ChatbotState.run_action(a["do"], a["href"], a["arg"]),
                     style={"whiteSpace": "normal", "textAlign": "left", "height": "auto", "minHeight": "26px", "padding": "4px 10px"})


def _sugg(t: rx.Var[str]) -> rx.Component:
    return rx.button(t, size="1", variant="outline", color_scheme="gray", radius="full", cursor="pointer", on_click=ChatbotState.send_text(t),
                     style={"whiteSpace": "normal", "textAlign": "left", "height": "auto", "padding": "3px 10px"})


def _source_badge(msg: rx.Var[ChatMessage]) -> rx.Component:
    return rx.badge(msg["badge"], size="1", variant="soft", margin_bottom="6px",
                    color_scheme=rx.cond(msg["source"] == "ai", "violet", rx.cond(msg["source"] == "info", "gray", "green")))


def _message(msg: rx.Var[ChatMessage]) -> rx.Component:
    is_user = msg["role"] == "user"
    return rx.hstack(
        rx.vstack(
            rx.box(
                rx.cond(~is_user & (msg["badge"] != ""), _source_badge(msg)),
                rx.el.div(rx.foreach(msg["segments"], lambda s: _segment(s, is_user)), style={"whiteSpace": "pre-wrap", "wordBreak": "break-word"}),
                rx.cond(~is_user & msg["long"], rx.button(rx.cond(msg["more"], "Show all", "Show less"), size="1", variant="ghost", cursor="pointer", margin_top="4px",
                                                           on_click=ChatbotState.toggle_more(msg["idx"]), aria_label="Show more or less of this answer")),
                rx.cond(~is_user & (msg["actions"].length() > 0), rx.el.div(rx.foreach(msg["actions"], _action_btn), class_name="cc-act")),
                background=rx.cond(is_user, ACCENT_SOLID, SURFACE_ALT), border=rx.cond(is_user, "1px solid transparent", f"1px solid {BORDER}"),
                padding="10px 14px", border_radius="12px", box_shadow="0 1px 2px rgba(0,0,0,.12)"),
            rx.hstack(
                rx.text(msg["time"], size="1", color=MUTED),
                rx.cond(~is_user, rx.hstack(
                    rx.icon_button(rx.icon("copy", size=12), variant="ghost", size="1", cursor="pointer", color_scheme="gray", title="Copy answer", aria_label="Copy answer", on_click=rx.set_clipboard(msg["text"])),
                    rx.cond(msg["rateable"], rx.hstack(
                        rx.icon_button(rx.icon("thumbs-up", size=12), variant=rx.cond(msg["feedback"] == "up", "soft", "ghost"), size="1", cursor="pointer", color_scheme=rx.cond(msg["feedback"] == "up", "green", "gray"),
                                       title="Helpful", aria_label="Mark helpful", on_click=ChatbotState.rate(msg["idx"], "up")),
                        rx.icon_button(rx.icon("thumbs-down", size=12), variant=rx.cond(msg["feedback"] == "down", "soft", "ghost"), size="1", cursor="pointer", color_scheme=rx.cond(msg["feedback"] == "down", "red", "gray"),
                                       title="Not helpful", aria_label="Mark not helpful", on_click=ChatbotState.rate(msg["idx"], "down")), spacing="0")),
                    spacing="0", align="center")),
                spacing="2", align="center"),
            rx.cond(~is_user & msg["last"] & (msg["suggestions"].length() > 0), rx.el.div(rx.foreach(msg["suggestions"], _sugg), class_name="cc-act")),
            spacing="1", align=rx.cond(is_user, "end", "start"), max_width="92%", width=rx.cond(is_user, "auto", "100%")),
        id="cc-msg-" + msg["idx"].to(str), justify=rx.cond(is_user, "end", "start"), align="end", width="100%", spacing="0")


def _chip(t: rx.Var[str]) -> rx.Component:
    return rx.button(t, size="1", variant="outline", color_scheme="gray", radius="full", cursor="pointer", on_click=ChatbotState.send_text(t))


def chatbot_toggle() -> rx.Component:
    return rx.fragment(
        rx.box(on_mount=ChatbotState.restore, display="none"),  # restores the saved conversation after a reload
        rx.cond(~ChatbotState.open, rx.icon_button(
            rx.icon("message-circle", size=20), variant="soft", size="2", cursor="pointer", on_click=ChatbotState.toggle,
            title="CardiCue Assistant", aria_label="Open CardiCue Assistant", aria_expanded=False, aria_controls="cc-chat-panel", id="cc-chat-toggle",
            class_name="cc-chat no-print", position="fixed", bottom="24px", right="24px")))


def chatbot_panel() -> rx.Component:
    return rx.cond(
        ChatbotState.open,
        rx.flex(
            rx.hstack(
                rx.icon("message-circle", size=20, color=BLUE, flex_shrink="0"),
                rx.vstack(rx.text("CardiCue Assistant", weight="bold", color=NAVY, size="2"),
                          rx.text(ChatbotState.status_line, size="1", color=MUTED, title="Rules answer navigation and exact live questions instantly; the local AI handles open questions. Patient data never leaves this computer."),
                          spacing="0", align="start"),
                rx.spacer(),
                rx.icon_button(rx.icon("download", size=14), variant="ghost", size="1", cursor="pointer", title="Save this chat as a text file", aria_label="Save chat", on_click=ChatbotState.save_chat),
                rx.icon_button(rx.icon("arrow-up-to-line", size=14), variant="ghost", size="1", cursor="pointer", title="Jump to top", aria_label="Jump to top", on_click=ChatbotState.scroll_top),
                rx.icon_button(rx.cond(ChatbotState.expanded, rx.icon("minimize-2", size=14), rx.icon("maximize-2", size=14)), variant="ghost", size="1", cursor="pointer",
                               title="Maximize / restore (keeps the top bar and sidebar visible)", aria_label="Maximize or restore chat", on_click=ChatbotState.toggle_expand),
                rx.icon_button(rx.icon("trash-2", size=14, color=BLUE), variant="ghost", size="1", cursor="pointer", color_scheme="gray", title="Delete chat (clears the conversation and what I remember)",
                               aria_label="Delete chat", on_click=ChatbotState.clear),
                rx.icon_button(rx.icon("x", size=16), variant="soft", size="1", cursor="pointer", aria_label="Close assistant", title="Close (Esc)", id="cc-chat-close", on_click=ChatbotState.toggle),
                align="center", width="100%", padding="12px 16px", background=TINT, border_bottom=f"1px solid {BORDER}", flex_shrink="0", class_name="cc-bar"),
            rx.hstack(
                rx.input(value=ChatbotState.search_query, on_change=ChatbotState.set_search, placeholder="Search messages...", size="1", width="100%",
                         aria_label="Search conversation messages", auto_complete="off"),
                rx.cond(ChatbotState.search_query != "", rx.hstack(
                    rx.text(ChatbotState.active_match_text, size="1", color=MUTED, white_space="nowrap"),
                    rx.icon_button(rx.icon("chevron-up", size=12), variant="ghost", size="1", cursor="pointer", title="Previous match", aria_label="Previous match", on_click=ChatbotState.prev_match),
                    rx.icon_button(rx.icon("chevron-down", size=12), variant="ghost", size="1", cursor="pointer", title="Next match", aria_label="Next match", on_click=ChatbotState.next_match),
                    spacing="1", align="center", flex_shrink="0")),
                spacing="1", align="center", width="100%", padding="8px 12px", background=SURFACE_ALT, border_bottom=f"1px solid {BORDER}", flex_shrink="0", class_name="cc-bar cc-col"),
            rx.cond(
                ChatbotState.display_messages.length() > 0,
                rx.flex(
                    rx.foreach(ChatbotState.display_messages, _message),
                    rx.cond(ChatbotState.typing | ChatbotState.streaming, rx.hstack(rx.spinner(size="1"), rx.text(rx.cond(ChatbotState.streaming, "Writing...", "Looking that up..."), size="1", color=MUTED),
                                                          rx.button("Stop", size="1", variant="ghost", cursor="pointer", on_click=ChatbotState.stop, aria_label="Stop generating"),
                                                          spacing="2", align="center", padding_left="4px", aria_live="polite")),
                    direction="column", gap="12px", width="100%", padding="16px", flex="1 1 0", min_height="0", overflow_y="auto",
                    id="cc-chat-scroll", class_name="cc-col", role="log", aria_live="polite", aria_label="Conversation"),
                rx.center(rx.vstack(rx.icon("message-square", size=32, color=ICON_MUTED), rx.text("Start a conversation", color=MUTED, size="2"), align="center", padding="40px"),
                          width="100%", flex="1 1 0", min_height="0")),
            rx.cond(ChatbotState.page_name != "", rx.text("You're on: " + ChatbotState.page_name + " - suggestions below fit this page", size="1", color=MUTED, padding="4px 16px 0 16px", background=SURFACE_ALT, class_name="cc-bar")),
            rx.el.div(rx.foreach(ChatbotState.chips, _chip), class_name="cc-chips", style={"background": SURFACE_ALT, "flexShrink": "0"}),
            rx.hstack(
                rx.text_area(value=ChatbotState.input_text, on_change=ChatbotState.set_input, placeholder="Ask a question or say where to go...  (Enter = send, Shift+Enter = new line)",
                             size="2", width="100%", rows="2", resize="none", id="cc-chat-input", aria_label="Message to the assistant", auto_complete=False),
                rx.icon_button(rx.icon("mic", size=16), variant="soft", color_scheme="gray", size="2", cursor="pointer", title="Speak instead of typing", aria_label="Voice input",
                               id="cc-chat-mic", on_click=rx.call_script("window.ccVoice && window.ccVoice()")),
                rx.button(rx.icon("send", size=14), "Send", size="2", cursor="pointer", on_click=ChatbotState.send, disabled=~ChatbotState.can_send, color_scheme="blue", id="cc-chat-send"),
                spacing="2", width="100%", padding="10px 16px 12px 16px", background=SURFACE_ALT, flex_shrink="0", align="end", class_name="cc-bar"),
            direction="column", background=SURFACE, border=f"1px solid {BORDER}", border_radius="12px", box_shadow="0 10px 40px rgba(0,0,0,.25)", overflow="hidden",
            class_name=rx.cond(ChatbotState.expanded, "cc-chat cc-full no-print", "cc-chat cc-win no-print"),
            id="cc-chat-panel", role="dialog", aria_label="CardiCue Assistant", aria_modal="false"))