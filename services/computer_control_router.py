"""
Router entry point for computer control (docs/07 Sections 15-16 and 37; CC-1a Step 17).

    typed/voice message -> tool_router (deterministic keyword planner) -> tool `computer_control`
    -> ComputerControlRuntime.run(verbatim utterance) -> session -> fast path -> gate -> worker

- Reached ONLY through the deterministic keyword route with the user's verbatim message (set_text provenance);
  the LLM planner can neither see nor call this tool.
- Needs a host-provided runtime (the worker + the computer_control_steps audit log). Without one the tool is
  UNAVAILABLE; it never starts a worker by itself.
- Requires signed Evie identity (production_identity_verified with bundle lookup FOUND) before a session starts
  AND before every dispatch. Otherwise nothing runs.
- "stop" cancels the one active session (ActiveSessionSlot); it never starts one.
"""

import logging
import re
import time
import uuid
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)

from services.computer_control.chooser import AppRef, ChooserInput
from services.computer_control.chooser_boundary import FastPathChooser
from services.computer_control.fast_path import FastPathResult, fast_path
from services.computer_control.gate import derive_allowed_apps
from services.computer_control.models import ActionStatus, Op, normalize_voice_transcript
from services.computer_control.orchestrator import Orchestrator
from services.computer_control.session import ActiveSessionSlot, ComputerControlSession, SessionConflict
from services import debug_transcripts
from services.event_log import reason_code

FINDER = "com.apple.finder"
TOOL_NAME = "computer_control"
# Non-sensitive verification facts only (never text, labels or values)
SUMMARY_EVIDENCE = ("verifier", "visible_before", "visible_after", "range_before", "range_after", "frontmost_after",
                    "exact_text", "target_bundle")


def split_compound_commands(utterance: str) -> List[str]:
    """Splits a compound sentence transcript into sequential sub-commands based on conjunctions."""
    if not utterance or not utterance.strip():
        return []
    pattern = r"\s+(?:and\s+then|after\s+that|then|and|also|plus|;|,)\s+"
    parts = re.split(pattern, utterance.strip(), flags=re.IGNORECASE)
    commands = []
    for p in parts:
        clean_p = p.strip()
        clean_p = re.sub(r"^[^\w\s]+|[^\w\s]+$", "", clean_p).strip()
        if clean_p:
            commands.append(clean_p)
    return commands if commands else [utterance.strip()]


_VERB_PUNCTUATION = re.compile(r"^((?:switch|change|go)(?:\s+back)?\s+to|[a-z]+)\s*[,;:.!?-]+\s*")


def normalize_transcript(text: str) -> str:
    """
    Normalize incoming transcript before matching:
    - Lowercase
    - Strip trailing/leading punctuation
    - Strip conversational fillers ("please", "can you", "evie", "hey evie", "could you", "i want to", "let's", "go ahead and")
    - Strip conversational suffixes ("for me", "for us", "please")
    - Collapse extra whitespace
    """
    if not text:
        return ""
    t = text.lower().strip()
    # Strip leading/trailing punctuation except alphanumeric and space
    t = re.sub(r"^[^\w\s]+|[^\w\s]+$", "", t).strip()

    prefixes = [
        r"^\s*(?:hey|hi|hello|okay|ok)?\s*evie\b\s*,?\s*",
        r"^\s*(?:can|could|would)\s+you\s+(?:please\s*)?(?:go\s+ahead\s+and\s+)?",
        r"^\s*(?:i\s+want\s+(?:you\s+)?to\s+)",
        r"^\s*(?:let's|lets)\s+",
        r"^\s*(?:can|could)\s+we\s+(?:please\s*)?",
        r"^\s*please\s+",
    ]
    changed = True
    while changed:
        changed = False
        for p in prefixes:
            new_t = re.sub(p, "", t, flags=re.IGNORECASE).strip()
            new_t = re.sub(r"^[^\w\s]+", "", new_t).strip()
            if new_t and new_t != t:
                t = new_t
                changed = True

    # DECISIONS.md #41: punctuation straight after the leading verb is dropped ("Open, calculator." -> "open
    # calculator"); whisper writes it, and it is never part of a command. Nothing later in the sentence changes.
    t = _VERB_PUNCTUATION.sub(r"\1 ", t).strip()

    # Strip trailing conversational suffixes
    t = re.sub(r"\s+(?:for\s+me|for\s+us|please|right\s+now|real\s+quick)$", "", t, flags=re.IGNORECASE).strip()
    # Collapse multiple spaces
    t = re.sub(r"\s+", " ", t)
    return t


def normalize_conversational_intent(utterance: str) -> List[str]:
    """Conversational NLP intent router: extracts intent from continuous natural speech and handles compound sentences."""
    parts = split_compound_commands(utterance)
    normalized_intents = []

    for part in parts:
        norm = normalize_transcript(part)
        # Fix merged clicks: "clickbank" -> "click bank", "clickyoutube" -> "click youtube"
        norm = re.sub(r"\bclick([a-zA-Z]+)\b", r"click \1", norm, flags=re.I)

        # DECISIONS.md #9: no phrase rewrites into other verbs. "press space" stays a key press, "select all" stays
        # select-all, and "take a picture" is not turned into a click on a guessed label; the fast path's own
        # grammar decides what each verb means.

        # Direct Navigation intent: "go to youtube", "go to my hmt", "visit wikipedia"
        m_nav = re.search(r"\b(?:go\s+to|navigate\s+to|visit)\s+(?P<site>.*?)$", norm, re.I)
        if m_nav and m_nav.group("site"):
            site = m_nav.group("site").strip()
            if site and site.lower() not in ("the", "a", "an", "next line"):
                normalized_intents.append(f"go to {site}")
                continue

        # Quit alias intent: "quick photos", "exit safari", "kill calculator". "close ..." is NOT a quit: it may name
        # a window, document or tab, so the fast path's close grammar decides (DECISIONS.md #9).
        m_quit = re.search(r"\b(?:quick|exit|kill|quit)\s+(?:the\s+)?(?P<app>.*?)(?:\s+app|\s+application)?$", norm, re.I)
        if m_quit and m_quit.group("app"):
            app_name = m_quit.group("app").strip()
            if app_name and app_name not in ("up", "the", "a", "an"):
                app_lower = app_name.lower()
                if app_lower in ("note", "notes"):
                    app_name = "Notes"
                elif app_lower in ("find out", "find", "finder"):
                    app_name = "Finder"
                elif app_lower in ("photo", "photos"):
                    app_name = "Photos"
                normalized_intents.append(f"quit {app_name}")
                continue

        # Conversational app intent: "open up the notes app for me", "launch safari" -> "open notes", "open safari"
        m_open = re.search(r"\b(?:open\s+up|launch|start|open)\s+(?:the\s+)?(?P<app>.*?)(?:\s+app|\s+application)?$", norm, re.I)
        if m_open and m_open.group("app"):
            app_name = m_open.group("app").strip()
            if app_name and app_name not in ("up", "the"):
                app_lower = app_name.lower()
                if app_lower in ("note", "notes"):
                    app_name = "Notes"
                elif app_lower in ("find out", "find", "finder"):
                    app_name = "Finder"
                elif app_lower in ("photo", "photos"):
                    app_name = "Photos"
                normalized_intents.append(f"open {app_name}")
                continue

        # Web Search intent: "search for cat pictures", "search python docs", "google weather"
        m_search = re.search(r"\b(?:search\s+for|search|google)\s+(?P<query>.*?)$", norm, re.I)
        if m_search and m_search.group("query"):
            query = m_search.group("query").strip()
            if query and query.lower() not in ("for", "the", "a", "an"):
                normalized_intents.append(f"search {query}")
                continue

        # Scroll intent: "can you scroll down a bit", "scroll" -> "scroll down"
        if "scroll" in norm:
            if "up" in norm:
                normalized_intents.append("scroll up")
                continue
            if "down" in norm:
                normalized_intents.append("scroll down")
                continue
            normalized_intents.append("scroll")
            continue

        normalized_intents.append(norm if norm else part)

    return normalized_intents


def classify(utterance: str, installed_apps: Sequence[AppRef] = ()) -> Optional[FastPathResult]:
    """Conversational NLP classifier: extracts intent and routes to FastPath/AX pipeline."""
    intents = normalize_conversational_intent(utterance)
    for norm_intent in intents:
        _, norm_text = normalize_voice_transcript(norm_intent)
        ci = ChooserInput(obs_id="text-only", utterance=norm_text[:2000] or " ",
                          app=AppRef(bundle_id="com.evie-assistant.none"), step=1, budget_remaining=0)
        result = fast_path(ci, installed_apps=installed_apps)
        if result.kind != "NO_MATCH":
            return result
    return None


# Router capture policy (conservative, docs/07 Section 37): the router hands a message to computer control only
# when it is unambiguously a computer-control command. "open ..." stays with open_app / findings phrasing, and
# "write ..." / "enter ..." are common chat requests ("write a summary"), so only "type ..." reaches set_text.
_NOT_CAPTURED = re.compile(r"^\s*(open|write|enter)\b", re.I)


# Unambiguous command verbs: routed to computer control BEFORE intent parsing (so "type hello" is not a greeting).
_STRONG = re.compile(r"^\s*(type|scroll|click|tap|press|align|fully\s+justify|switch\s+to|switch\s+back\s+to|"
                     r"change\s+to|activate|bring|center|left[- ]align|right[- ]align|justify)\b", re.I)


def is_computer_control_command(utterance: str) -> bool:
    if not utterance or not utterance.strip() or _NOT_CAPTURED.match(utterance):
        return False
    return classify(utterance) is not None


def is_strong_computer_control_command(utterance: str) -> bool:
    return is_computer_control_command(utterance) and bool(_STRONG.match(utterance))


def reply_for(summary: Dict[str, Any]) -> str:
    """A short, content-free reply: never echoes typed text or screen content."""
    status = summary.get("status")
    reason = str(summary.get("reason") or summary.get("stop_reason") or "")
    if "TIMEOUT" in reason or "TIMEOUT" in str(status):
        return "TIMEOUT: Command execution timed out."
    if status != "SESSION_ENDED":
        return {"STOPPED": "Stopped.", "NOTHING_TO_STOP": "Nothing is running.", "BUSY": "Another task is running.",
                "IDENTITY_NOT_VERIFIED": "Computer control isn't available in this runtime.",
                "UNAVAILABLE": "Computer control isn't available here.",
                "OBSERVE_FAILED": "I couldn't read the screen, so I did nothing."}.get(status, "I did nothing.")
    state = summary.get("final_state")
    if state == "DONE_VERIFIED" or (state == "DONE_UNVERIFIED" and summary.get("actions")):
        return "Done."
    if state in ("ASKING", "CLARIFICATION_NEEDED"):
        return question_for(summary.get("ask_reason"))
    if state == "CANCELLED":
        return "Stopped."
    reason = summary.get("stop_reason") or ""
    for code, text in _BLOCKED_REPLIES:
        if code in reason:
            return text
    return "I didn't do that."


_ASK_QUESTIONS = {
    "UNRESOLVED_REFERENCE": "Which one do you mean?",
    "AMBIGUOUS_TARGET": "More than one control matches. Which one do you mean?",
    "AMBIGUOUS_APP": "More than one app has that name. Which one do you mean?",
    "AMBIGUOUS_CLOSE_TARGET": "Should I close the window or quit the app?",
    "APP_REQUIRED": "Which app do you mean?",
    "UNKNOWN_APP": "I don't know that app. Which app do you mean?",
    "TEXT_REQUIRED": "What should I type?",
    "DIRECTION_REQUIRED": "Should I scroll up or down?",
    "SCROLL_FORM_NOT_UNDERSTOOD": "Should I scroll up or down?",
    "USER_TAKEOVER": "The active app changed. Should I continue?",
    "CONFIRMATION_REQUIRED": "Are you sure?",
    "CONTROL_NOT_FOUND": "I couldn't find that control. Which button should I click?",
    "TARGET_NOT_FOUND": "I couldn't find that control. Which button should I click?",
    "NO_TEXT_TARGET": "I couldn't find a text field. Where should I type?",
    "NO_SCROLLABLE_AREA": "I couldn't find a scrollable area. Which section should I scroll?",
}


def question_for(ask_reason: Optional[str]) -> str:
    """A spoken clarification for an ASK reason code (content-free)."""
    return _ASK_QUESTIONS.get(ask_reason or "", "I need more detail before I do that.")


# Content-free explanations keyed by reason codes (never screen text, labels or typed text).
_BLOCKED_REPLIES = (
    ("ALREADY_FRONTMOST", "That app is already in front."),
    ("CONTROL_NOT_FOUND", "I can't see a control with that name, so I did nothing."),
    ("CONTROL_DISABLED", "That control is disabled, so I did nothing."),
    ("DESTRUCTIVE_LABEL", "That looks destructive, so I won't click it."),
    ("NO_TEXT_SELECTED", "Nothing is selected, so there was nothing to copy."),
    ("CLIPBOARD_CONCEALED", "The clipboard holds a protected item, so I won't paste it."),
    ("CLIPBOARD_HAS_NO_TEXT", "The clipboard has no text to paste."),
    ("SECURE_FIELD", "I don't act on password fields."),
    ("EVIE_SELF", "I won't act on myself."),
    ("OBSERVATION_DEGRADED", "I couldn't read that window completely, so I did nothing."),
    ("NOT_MAIN_WINDOW", "That isn't in the main window, so I did nothing."),
    ("USER_TAKEOVER", "The active app changed, so I stopped."),
)


class _Clock:
    def now(self) -> float:
        return time.monotonic()


class ComputerControlRuntime:
    """Host-provided runtime: the worker (running under the HOST process identity) and the audit log."""

    def __init__(self, worker, step_log, *, checkpoint: Optional[Callable[[str, ComputerControlSession], None]] = None,
                 clock=None):
        self.worker, self.step_log, self.extra_checkpoint = worker, step_log, checkpoint
        self.clock = clock or _Clock()
        self.slot = ActiveSessionSlot()
        self.history: List[Dict[str, Any]] = []
        self.target_bundle_id: Optional[str] = None

    def identity(self) -> Tuple[bool, List[str]]:
        status = self.worker.probe()
        p = status.probe
        resp = p.identity.responsible if p else None
        found = bool(resp and resp.bundle_lookup and resp.bundle_lookup.status == "FOUND")
        ok = bool(p and p.production_identity_verified and found)
        return ok, (list(p.production_identity_reasons) if p else ["NO_PROBE"]) + ([] if found else ["LOOKUP_NOT_FOUND"])

    def reset_session(self) -> None:
        """Immediately resets active session state and releases the session slot lock."""
        self.slot.reset()

    def run(self, utterance: str) -> Dict[str, Any]:
        started = time.monotonic()
        try:
            from native_ui import update_transcript
            update_transcript(utterance)
        except Exception:
            pass

        sub_commands = normalize_conversational_intent(utterance)
        if not sub_commands:
            sub_commands = [utterance]

        results = []
        try:
            for cmd in sub_commands:
                res = self._run_single_command(cmd, started=time.monotonic())
                results.append(res)
                if isinstance(res, dict):                       # opt-in only (DECISIONS.md #28): codes, no text
                    debug_transcripts.record(
                        "result", status=res.get("status"), final_state=res.get("final_state"),
                        stop_reason=reason_code(res.get("stop_reason")) if res.get("stop_reason") else None,
                        ask_reason=reason_code(res.get("ask_reason")) if res.get("ask_reason") else None,
                        actions=[f"{a.get('op')}:{a.get('status')}:{a.get('verification')}"
                                 for a in res.get("actions") or [] if isinstance(a, dict)])
        finally:
            self.reset_session()

        if len(results) == 1:
            return self._done(results[0], started)

        all_actions = []
        last_status = "SESSION_ENDED"
        last_final_state = "DONE_VERIFIED"
        stop_reason = None
        ask_reason = None
        total_audit_failures = 0

        for r in results:
            if isinstance(r, dict):
                if "actions" in r and isinstance(r["actions"], list):
                    all_actions.extend(r["actions"])
                if r.get("status") and r.get("status") != "SESSION_ENDED":
                    last_status = r["status"]
                if r.get("final_state"):
                    last_final_state = r["final_state"]
                if r.get("stop_reason"):
                    stop_reason = r["stop_reason"]
                if r.get("ask_reason"):
                    ask_reason = r["ask_reason"]
                total_audit_failures += r.get("audit_failures", 0)

        combined = {
            "status": last_status,
            "session_id": f"cc-{uuid.uuid4().hex[:12]}",
            "final_state": last_final_state,
            "stop_reason": stop_reason,
            "ask_reason": ask_reason,
            "actions": all_actions,
            "audit_failures": total_audit_failures,
            "sub_commands": sub_commands,
        }
        return self._done(combined, started)

    def _run_single_command(self, utterance: str, started: float) -> Dict[str, Any]:
        raw_transcript, norm_text = normalize_voice_transcript(utterance)
        cmd_text = norm_text if norm_text else utterance
        installed = []
        if hasattr(self.worker, "installed_apps"):
            try:
                raw_installed = self.worker.installed_apps()
                installed = [AppRef(bundle_id=a.bundle_id, name=a.name) for a in raw_installed]
            except Exception:
                installed = []
        fp = classify(cmd_text, installed_apps=installed)
        debug_transcripts.record("normalized", received=utterance, normalized=cmd_text,   # opt-in (DECISIONS.md #28)
                                 rule=fp.rule if fp is not None else None)
        if fp is None:
            m_interaction = re.match(r"^\s*(?:click|select|press|tap)\s+(?:on\s+)?(?P<target>.+)$", cmd_text, re.I)
            if m_interaction and m_interaction.group("target"):
                target_str = m_interaction.group("target").strip()
                if target_str and target_str.lower() not in ("on", "the", "a", "an"):
                    fp = FastPathResult(kind="DECISION", rule="click", decision={"status": "ACTION", "op": Op.CLICK_ELEMENT})

        if fp is None:
            return {"status": "NOT_A_COMMAND", "raw_transcript": raw_transcript, "normalized_transcript": cmd_text}
        if fp.kind == "STOP":
            current = self.slot.current
            if current is not None and not current.is_terminal:
                current.cancel("USER_STOP")
                return {"status": "STOPPED", "session_id": current.session_id}
            return {"status": "NOTHING_TO_STOP"}
        ok, reasons = self.identity()
        if not ok:                                              # no session starts without signed Evie identity
            return {"status": "IDENTITY_NOT_VERIFIED", "reasons": reasons}
        # App-level commands name their app; they never act inside the frontmost app's windows, so they observe
        # Finder (always running) instead of a possibly huge or degraded frontmost app.
        activation = fp.rule in ("activate", "quit")
        if activation:
            pre = self.worker.observe(bundle_id=FINDER)
            if pre.status != "OK" or pre.observation is None:
                return {"status": "OBSERVE_FAILED", "reason": f"{pre.status}:{pre.reason}"}
            observe_bundle = FINDER
        elif self.target_bundle_id:
            pre = self.worker.observe(bundle_id=self.target_bundle_id)
            if pre.status != "OK" or pre.observation is None:
                self.target_bundle_id = None
                return {"status": "OBSERVE_FAILED", "reason": f"{pre.status}:{pre.reason}"}
            observe_bundle = self.target_bundle_id
        else:
            pre = self.worker.observe(frontmost=True)
            if pre.status != "OK" or pre.observation is None:
                return {"status": "OBSERVE_FAILED", "reason": f"{pre.status}:{pre.reason}"}
            observe_bundle = pre.observation.app.bundle_id

        obs0 = pre.observation

        print(f"3 CANDIDATES targets={len(obs0.targets)}", flush=True)
        allowed = derive_allowed_apps(cmd_text, obs0.frontmost, obs0.running_apps, installed_apps=installed) or frozenset({obs0.app.bundle_id})
        session = ComputerControlSession(f"cc-{uuid.uuid4().hex[:12]}", cmd_text, allowed, clock=self.clock, installed_apps=installed)
        try:
            self.slot.claim(session, preempt=True)              # one active session; preempts stale non-terminal session
        except SessionConflict:
            return {"status": "BUSY"}
        try:
            session.start(self.worker.status.probe.to_permission_status())

            def checkpoint(where: str) -> None:
                if where == "before_execute" and not session.is_terminal and not self.identity()[0]:
                    session.cancel("IDENTITY_NOT_VERIFIED")
                if self.extra_checkpoint is not None:
                    self.extra_checkpoint(where, session)

            orchestrator = Orchestrator(session, lambda bundle: self.worker.observe(bundle_id=bundle), self._act,
                                        checkpoint=checkpoint, step_log=self.step_log)
            chooser = FastPathChooser()
            # Wrap chooser to pass installed_apps
            class _InstalledChooser:
                def choose(self, u, o, recent=(), step=1, allowed_apps=()):
                    return chooser.choose(u, o, recent=recent, step=step, allowed_apps=allowed_apps, installed_apps=installed)

            try:
                result = orchestrator.run_command(_InstalledChooser(), observe_bundle)
            except Exception as e:
                import traceback
                print(f"EXCEPT IN RUN_COMMAND: {type(e).__name__}", flush=True)
                traceback.print_exc()
                raise

            # Update universal target application context upon successful app activation / quit
            if result.final_state.value in ("DONE_VERIFIED", "DONE_UNVERIFIED"):
                for step in result.steps:
                    if step.op == Op.ACTIVATE_APP and (step.status == ActionStatus.SUCCESS or step.verification in ("VERIFIED", "VERIFIED_NO_CHANGE")):
                        bundle = step.evidence.get("target_bundle")
                        if isinstance(bundle, str) and bundle:
                            self.target_bundle_id = bundle
                    elif step.op == Op.QUIT_APP and step.status == ActionStatus.SUCCESS:
                        quit_bundle = step.evidence.get("target_bundle")
                        if self.target_bundle_id and quit_bundle == self.target_bundle_id:
                            self.target_bundle_id = None
        finally:
            self.slot.release(session)
        return {
            "status": "SESSION_ENDED", "session_id": session.session_id, "final_state": result.final_state.value,
            "stop_reason": result.stop_reason, "ask_reason": result.ask_reason,
            "actions": [{"op": s.op.value, "status": s.status.value if s.status else None,
                         "verification": s.verification, "reason": s.reason, "gate": s.gate,
                         **{k: s.evidence[k] for k in SUMMARY_EVIDENCE if k in s.evidence}} for s in result.steps],
            "audit_failures": orchestrator.audit_failures}

    def _act(self, request, utterance, allowed_apps):
        return self.worker.act(request, utterance=utterance, allowed_apps=allowed_apps)

    def _done(self, summary: Dict[str, Any], started: float) -> Dict[str, Any]:
        summary["seconds"] = round(time.monotonic() - started, 3)
        self.history.append(summary)
        return summary


_RUNTIME: Optional[ComputerControlRuntime] = None


def set_runtime(runtime: Optional[ComputerControlRuntime]) -> None:
    global _RUNTIME
    _RUNTIME = runtime
    from services.computer_control.container import set_container
    if runtime is None:
        set_container(None)


def get_runtime() -> Optional[ComputerControlRuntime]:
    return _RUNTIME


def handle(command: str) -> Dict[str, Any]:
    runtime = get_runtime()
    if runtime is None:
        return {"status": "UNAVAILABLE", "reason": "NO_COMPUTER_CONTROL_RUNTIME"}
    return runtime.run(command)
