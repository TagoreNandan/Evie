"""
The on-screen transcript panel for push-to-talk (DECISIONS.md #56): the top-centre overlay in native_ui.py shows
"Listening...", "Transcribing...", then the words whisper heard, and hides when the session closes.

The panel only DISPLAYS text; nothing it shows is logged. A panel that cannot start never blocks or breaks a
command: every call is a no-op after the first failure, which prints one code (`PANEL_UNAVAILABLE`).
"""
from typing import Callable

LISTENING = "Listening..."
TRANSCRIBING = "Transcribing..."
NOT_HEARD = "I didn't catch that."
CLEAR_AFTER_S = 3.0


def idle_text(mode: str) -> str:
    return f"{'Hold' if mode == 'hold' else 'Press'} Control+Option+E to talk"


class NullPanel:
    def idle(self, text: str) -> None: ...
    def show(self, text: str) -> None: ...
    def clear_after(self, seconds: float) -> None: ...
    def hide(self) -> None: ...


class NativePanel:
    """Forwards to native_ui (imported lazily; bundled in Evie.app by build_evie_app.sh)."""

    def __init__(self, emit: Callable[[str], None] = lambda line: print(line, flush=True), loader=None):
        self._emit, self._loader = emit, loader or self._import
        self._ui = None
        self._failed = False

    @staticmethod
    def _import():
        import native_ui
        return native_ui

    def _call(self, name: str, *args) -> None:
        if self._failed:
            return
        try:
            if self._ui is None:
                self._ui = self._loader()
            getattr(self._ui, name)(*args)
        except Exception as e:
            self._failed = True
            self._emit(f"PANEL_UNAVAILABLE {type(e).__name__}")     # the class name only, never the text

    def idle(self, text: str) -> None:
        self._call("set_idle", text)

    def show(self, text: str) -> None:
        self._call("update_transcript", text)

    def clear_after(self, seconds: float) -> None:
        self._call("schedule_auto_clear", seconds)

    def hide(self) -> None:
        self._call("hide_overlay")
