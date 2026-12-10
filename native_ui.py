"""
Global macOS Native Overlay (Dynamic Island) using AppKit.NSWindow and PyObjC.

Runs in a non-blocking background process with a running Cocoa event loop
(AppHelper.runConsoleEventLoop) so it floats over all native macOS apps
at NSStatusWindowLevel without blocking Uvicorn or FastAPI.
"""

import logging
import multiprocessing
import os
import sys
import time
from typing import Optional

logger = logging.getLogger(__name__)

_OVERLAY_PROCESS: Optional[multiprocessing.Process] = None
_OVERLAY_QUEUE: Optional[multiprocessing.Queue] = None
IDLE_TEXT = "Evie Voice Listening..."


def _run_cocoa_overlay_process(queue: multiprocessing.Queue):
    """Target function for background process running the Cocoa event loop."""
    try:
        import AppKit
        from AppKit import (
            NSPanel,
            NSWindowStyleMaskBorderless,
            NSBackingStoreBuffered,
            NSStatusWindowLevel,
            NSMainMenuWindowLevel,
            NSScreenSaverWindowLevel,
            NSColor,
            NSScreen,
            NSVisualEffectView,
            NSVisualEffectMaterialDark,
            NSVisualEffectBlendingModeBehindWindow,
            NSVisualEffectStateActive,
            NSTextField,
            NSTextAlignmentCenter,
            NSFont,
            NSMakeRect,
            NSWindowCollectionBehaviorCanJoinAllSpaces,
            NSWindowCollectionBehaviorStationary,
            NSWindowCollectionBehaviorIgnoresCycle,
            NSTimer,
            NSObject,
        )
        from PyObjCTools import AppHelper
    except Exception as e:
        sys.stderr.write(f"[NATIVE UI PROCESS ERROR] Failed to import PyObjC/AppKit: {e}\n")
        return

    main_screen = NSScreen.mainScreen()
    sw = main_screen.frame().size.width if main_screen else 1920
    sh = main_screen.frame().size.height if main_screen else 1080
    w, h = 480, 48
    top_margin = 12
    x = (sw - w) / 2.0
    y = sh - h - top_margin
    frame = NSMakeRect(x, y, w, h)

    # Borderless floating NSPanel set to top-most window level (NSScreenSaverWindowLevel / NSMainMenuWindowLevel)
    style_mask = NSWindowStyleMaskBorderless
    window = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
        frame, style_mask, NSBackingStoreBuffered, False
    )
    window.setLevel_(NSScreenSaverWindowLevel)
    window.setOpaque_(False)
    window.setBackgroundColor_(NSColor.clearColor())
    window.setHasShadow_(True)
    window.setIgnoresMouseEvents_(True)
    window.setHidesOnDeactivate_(False)
    window.setCanHide_(False)
    window.setCollectionBehavior_(
        NSWindowCollectionBehaviorCanJoinAllSpaces
        | NSWindowCollectionBehaviorStationary
        | NSWindowCollectionBehaviorIgnoresCycle
    )

    # Dark translucent visual effect view
    content_view = window.contentView()
    effect_view = NSVisualEffectView.alloc().initWithFrame_(NSMakeRect(0, 0, w, h))
    effect_view.setMaterial_(NSVisualEffectMaterialDark)
    effect_view.setBlendingMode_(NSVisualEffectBlendingModeBehindWindow)
    effect_view.setState_(NSVisualEffectStateActive)
    effect_view.setWantsLayer_(True)
    layer = effect_view.layer()
    if layer:
        layer.setCornerRadius_(h / 2.0)
        layer.setMasksToBounds_(True)

    content_view.addSubview_(effect_view)

    # Text label for live whisper transcript
    label = NSTextField.alloc().initWithFrame_(NSMakeRect(16, 4, w - 32, h - 8))
    label.setEditable_(False)
    label.setSelectable_(False)
    label.setDrawsBackground_(False)
    label.setBezeled_(False)
    label.setAlignment_(NSTextAlignmentCenter)
    label.setTextColor_(NSColor.whiteColor())
    label.setFont_(NSFont.systemFontOfSize_weight_(15.0, 0.4))
    label.setStringValue_(IDLE_TEXT)
    effect_view.addSubview_(label)

    window.orderFrontRegardless()

    class TimerTarget(NSObject):
        def __init__(self):
            self.visible = True
            self.reset_at = None
            self.idle = IDLE_TEXT

        def timerFired_(self, timer):
            try:
                now = time.monotonic()
                while not queue.empty():
                    msg = queue.get_nowait()
                    action = msg.get("action")
                    if action == "HIDE":
                        window.orderOut_(None)
                        self.visible = False
                        self.reset_at = None
                    elif action in ("SHOW", "UPDATE"):
                        text = msg.get("text")
                        if text:
                            label.setStringValue_(str(text))
                        window.orderFrontRegardless()
                        self.visible = True
                        self.reset_at = None
                    elif action == "IDLE":                     # DECISIONS.md #56: the text a clear returns to
                        self.idle = str(msg.get("text") or getattr(self, "idle", IDLE_TEXT))
                        label.setStringValue_(self.idle)
                        window.orderFrontRegardless()
                        self.visible = True
                        self.reset_at = None
                    elif action == "SCHEDULE_AUTO_CLEAR":
                        delay = msg.get("delay", 3.0)
                        self.reset_at = now + delay

                if self.reset_at is not None and now >= self.reset_at:
                    label.setStringValue_(getattr(self, "idle", IDLE_TEXT))   # alloc().init() skips __init__
                    self.reset_at = None

                if self.visible:
                    window.orderFrontRegardless()
            except Exception:
                pass

    target = TimerTarget.alloc().init()
    NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
        0.05, target, "timerFired:", None, True
    )

    AppHelper.runConsoleEventLoop()


def _ensure_process_running():
    global _OVERLAY_PROCESS, _OVERLAY_QUEUE
    if _OVERLAY_PROCESS is None or not _OVERLAY_PROCESS.is_alive():
        ctx = multiprocessing.get_context("spawn")
        _OVERLAY_QUEUE = ctx.Queue()
        _OVERLAY_PROCESS = ctx.Process(target=_run_cocoa_overlay_process, args=(_OVERLAY_QUEUE,))
        _OVERLAY_PROCESS.daemon = True
        _OVERLAY_PROCESS.start()


def show_overlay(text: str = "Evie Listening..."):
    """Displays the global native Dynamic Island overlay window."""
    try:
        _ensure_process_running()
        if _OVERLAY_QUEUE:
            _OVERLAY_QUEUE.put({"action": "SHOW", "text": text})
    except Exception as e:
        logger.warning("Failed to show native overlay: %s", e)


def update_transcript(text: str):
    """Updates the live whisper transcript displayed in the global native overlay."""
    try:
        _ensure_process_running()
        if _OVERLAY_QUEUE:
            _OVERLAY_QUEUE.put({"action": "UPDATE", "text": text})
    except Exception as e:
        logger.warning("Failed to update native overlay transcript: %s", e)


def set_idle(text: str):
    """Shows the overlay with `text` and makes it the text an auto clear returns to (DECISIONS.md #56)."""
    try:
        _ensure_process_running()
        if _OVERLAY_QUEUE:
            _OVERLAY_QUEUE.put({"action": "IDLE", "text": text})
    except Exception as e:
        logger.warning("Failed to set native overlay idle text: %s", type(e).__name__)


def schedule_auto_clear(delay_s: float = 3.0):
    """Schedules an automatic reset of the overlay text back to Listening after delay_s seconds."""
    try:
        _ensure_process_running()
        if _OVERLAY_QUEUE:
            _OVERLAY_QUEUE.put({"action": "SCHEDULE_AUTO_CLEAR", "delay": delay_s})
    except Exception as e:
        logger.warning("Failed to schedule auto clear for native overlay: %s", e)


def hide_overlay():
    """Hides the global native Dynamic Island overlay window."""
    try:
        if _OVERLAY_QUEUE and _OVERLAY_PROCESS and _OVERLAY_PROCESS.is_alive():
            _OVERLAY_QUEUE.put({"action": "HIDE"})
    except Exception as e:
        logger.warning("Failed to hide native overlay: %s", e)
