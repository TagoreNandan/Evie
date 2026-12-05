"""
Unit and Integration Tests for Universal App-Independent Keyboard Shortcut & Synthetic Scroll-Wheel Layer.
"""

import unittest
from unittest.mock import MagicMock, patch

from services.shortcuts import (
    KeyboardShortcutSpec,
    ScrollShortcutSpec,
    SHORTCUT_LOOKUP,
    match_shortcut,
    normalize_transcript,
    post_shortcut_event,
    try_handle_shortcut,
)
from services.computer_control_router import ComputerControlRuntime


class TestShortcutNormalization(unittest.TestCase):
    def test_casing_and_punctuation(self):
        self.assertEqual(normalize_transcript("  NEW TAB! "), "new tab")
        self.assertEqual(normalize_transcript("Copy That???"), "copy that")
        self.assertEqual(normalize_transcript("SELECTION..."), "selection")

    def test_leading_fillers(self):
        self.assertEqual(normalize_transcript("please open new tab"), "open new tab")
        self.assertEqual(normalize_transcript("can you close tab"), "close tab")
        self.assertEqual(normalize_transcript("could you please select all"), "select all")
        self.assertEqual(normalize_transcript("evie take screenshot"), "take screenshot")
        self.assertEqual(normalize_transcript("hey evie scroll up a bit"), "scroll up a bit")
        self.assertEqual(normalize_transcript("i want to undo that"), "undo that")

    def test_trailing_fillers(self):
        self.assertEqual(normalize_transcript("paste that please"), "paste that")
        self.assertEqual(normalize_transcript("can you copy that please"), "copy that")

    def test_whitespace_collapsing(self):
        self.assertEqual(normalize_transcript("scroll   down   a   bit"), "scroll down a bit")


class TestShortcutMatching(unittest.TestCase):
    def test_keyboard_shortcut_mappings(self):
        # Cmd+T
        spec = match_shortcut("new tab")
        self.assertIsInstance(spec, KeyboardShortcutSpec)
        self.assertEqual(spec.keycode, 17)
        self.assertEqual(spec.modifiers, ("cmd",))
        self.assertEqual(match_shortcut("open new tab").keycode, 17)
        self.assertEqual(match_shortcut("open a new tab").keycode, 17)

        # Cmd+W
        spec = match_shortcut("close tab")
        self.assertIsInstance(spec, KeyboardShortcutSpec)
        self.assertEqual(spec.keycode, 13)
        self.assertEqual(spec.modifiers, ("cmd",))
        self.assertEqual(match_shortcut("close this tab").keycode, 13)

        # Cmd+A
        spec = match_shortcut("select all")
        self.assertIsInstance(spec, KeyboardShortcutSpec)
        self.assertEqual(spec.keycode, 0)
        self.assertEqual(spec.modifiers, ("cmd",))

        # Cmd+C
        spec = match_shortcut("copy")
        self.assertIsInstance(spec, KeyboardShortcutSpec)
        self.assertEqual(spec.keycode, 8)
        self.assertEqual(match_shortcut("copy that").keycode, 8)

        # Cmd+V
        spec = match_shortcut("paste")
        self.assertIsInstance(spec, KeyboardShortcutSpec)
        self.assertEqual(spec.keycode, 9)
        self.assertEqual(match_shortcut("paste that").keycode, 9)

        # Cmd+X
        spec = match_shortcut("cut")
        self.assertIsInstance(spec, KeyboardShortcutSpec)
        self.assertEqual(spec.keycode, 7)

        # Cmd+Z
        spec = match_shortcut("undo")
        self.assertIsInstance(spec, KeyboardShortcutSpec)
        self.assertEqual(spec.keycode, 6)
        self.assertEqual(match_shortcut("undo that").keycode, 6)

        # Cmd+Shift+4
        spec = match_shortcut("screenshot")
        self.assertIsInstance(spec, KeyboardShortcutSpec)
        self.assertEqual(spec.keycode, 21)
        self.assertEqual(spec.modifiers, ("cmd", "shift"))
        self.assertEqual(match_shortcut("take screenshot").keycode, 21)

    def test_scroll_shortcut_mappings(self):
        # Scroll up (delta_y > 0)
        spec = match_shortcut("scroll up")
        self.assertIsInstance(spec, ScrollShortcutSpec)
        self.assertGreater(spec.delta_y, 0)

        spec = match_shortcut("scroll up a bit")
        self.assertIsInstance(spec, ScrollShortcutSpec)
        self.assertGreater(spec.delta_y, 0)

        # Scroll down (delta_y < 0)
        spec = match_shortcut("scroll down")
        self.assertIsInstance(spec, ScrollShortcutSpec)
        self.assertLess(spec.delta_y, 0)

        spec = match_shortcut("scroll down a bit")
        self.assertIsInstance(spec, ScrollShortcutSpec)
        self.assertLess(spec.delta_y, 0)

    def test_unmatched_phrases_fall_through(self):
        self.assertIsNone(match_shortcut("click submit button"))
        self.assertIsNone(match_shortcut("open Photo Booth"))
        self.assertIsNone(match_shortcut("type hello world"))
        self.assertIsNone(match_shortcut("what is the weather today"))


class TestShortcutExecutionAndPipeline(unittest.TestCase):
    @patch("services.shortcuts.post_shortcut_event", return_value=True)
    def test_try_handle_shortcut_matched(self, mock_post):
        res = try_handle_shortcut("hey evie, open new tab!")
        self.assertIsNotNone(res)
        self.assertEqual(res["status"], "SESSION_ENDED")
        self.assertEqual(res["stop_reason"], "SHORTCUT_EXECUTED")
        self.assertEqual(res["final_state"], "DONE_VERIFIED")
        self.assertEqual(len(res["actions"]), 1)
        self.assertEqual(res["actions"][0]["shortcut"], "new_tab")
        mock_post.assert_called_once()

    def test_try_handle_shortcut_unmatched(self):
        res = try_handle_shortcut("click submit button")
        self.assertIsNone(res)

    @patch("services.shortcuts.post_shortcut_event", return_value=True)
    def test_router_bypasses_ax_on_shortcut_match(self, mock_post):
        mock_worker = MagicMock()
        mock_step_log = MagicMock()
        runtime = ComputerControlRuntime(mock_worker, mock_step_log)

        res = runtime.run("please copy that")
        self.assertEqual(res["status"], "SESSION_ENDED")
        self.assertEqual(res["stop_reason"], "SHORTCUT_EXECUTED")

        # AX observer must NEVER be called when shortcut matches
        mock_worker.observe.assert_not_called()
        mock_post.assert_called_once()

    def test_router_falls_through_to_ax_on_unmatched_phrase(self):
        mock_worker = MagicMock()
        mock_step_log = MagicMock()

        # A VERIFIED signed identity (DECISIONS.md #6), so the phrase reaches the AX path and stops at observation
        mock_probe = MagicMock()
        mock_probe.probe.identity.responsible.bundle_lookup.status = "FOUND"
        mock_probe.probe.production_identity_verified = True
        mock_probe.probe.production_identity_reasons = ()
        mock_worker.probe.return_value = mock_probe

        runtime = ComputerControlRuntime(mock_worker, mock_step_log)

        # "type hello" is not a shortcut, so it falls through to AX router logic
        res = runtime.run("type hello")
        self.assertNotEqual(res.get("stop_reason"), "SHORTCUT_EXECUTED")
        self.assertEqual(res["status"], "OBSERVE_FAILED")

    @patch("services.shortcuts.post_shortcut_event", return_value=True)
    def test_router_classifies_open_a_new_tab_as_shortcut(self, mock_post):
        from services.computer_control_router import classify, is_computer_control_command
        # DECISIONS.md #4: chat routing never captures "open ..." phrases; the runtime still runs the shortcut.
        self.assertFalse(is_computer_control_command("open a new tab"))
        fp = classify("open a new tab")
        self.assertIsNotNone(fp)
        self.assertEqual(fp.rule, "shortcut")

        mock_worker = MagicMock()
        mock_step_log = MagicMock()
        runtime = ComputerControlRuntime(mock_worker, mock_step_log)

        res = runtime.run("open a new tab")
        self.assertEqual(res["status"], "SESSION_ENDED")
        self.assertEqual(res["stop_reason"], "SHORTCUT_EXECUTED")
        mock_worker.observe.assert_not_called()
        mock_post.assert_called_once()


class TestNoAppSpecificMacros(unittest.TestCase):
    """Hard rule 1: the web-search, site-navigation and browser tab-search macros were removed."""

    @patch("services.shortcuts.post_shortcut_event")
    def test_removed_macros_fall_through_untouched(self, mock_post):
        for utterance in ("search for weather", "google cats", "go to youtube", "open github.com",
                          "visit wikipedia", "switch to the gmail tab"):
            self.assertIsNone(try_handle_shortcut(utterance), utterance)
        mock_post.assert_not_called()

    def test_shortcut_layer_cannot_launch_processes(self):
        import services.shortcuts as shortcuts
        self.assertFalse(hasattr(shortcuts, "subprocess"))
        self.assertFalse(hasattr(shortcuts, "URL_ALIASES"))


if __name__ == "__main__":
    unittest.main()
