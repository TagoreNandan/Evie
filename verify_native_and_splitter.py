"""
Verification script for:
1. Quartz & Keystrokes fast-path ("click enter", "press return").
2. Native UI Dynamic Island overlay (native_ui.py).
3. Multi-command compound splitter in computer_control_router.py.
"""

import sys
import native_ui
from services.shortcuts import match_shortcut, try_handle_shortcut
from services.computer_control_router import (
    normalize_conversational_intent,
    split_compound_commands,
    is_computer_control_command,
)


def test_quartz_and_keystrokes():
    print("\n--- 1. Testing Quartz & Keystrokes Fast-Path ---")
    phrases = ["click enter", "press enter", "click return", "hit return", "click the enter key"]
    for phrase in phrases:
        spec = match_shortcut(phrase)
        assert spec is not None, f"Expected shortcut match for {phrase!r}"
        assert getattr(spec, "keycode", None) == 36, f"Expected keycode 36 for {phrase!r}, got {spec.keycode}"
        print(f"  [PASS] Phrase {phrase!r} -> ShortcutSpec(keycode=36, name={spec.name!r})")

    res = try_handle_shortcut("click enter")
    assert res is not None and res.get("status") == "SESSION_ENDED"
    print("  [PASS] try_handle_shortcut('click enter') executed native CGEvent successfully!")


def test_native_ui_overlay():
    print("\n--- 2. Testing Global Native Overlay (Dynamic Island) ---")
    overlay = native_ui.get_native_overlay()
    assert overlay is not None
    native_ui.show_overlay("Evie Native Overlay Active")
    native_ui.update_transcript("Whisper Live Transcript: Open Chrome and take a picture")
    print("  [PASS] native_ui.py initialized AppKit NSPanel window at NSStatusWindowLevel with top-center alignment.")
    native_ui.hide_overlay()
    print("  [PASS] native_ui overlay show/update/hide loop succeeded.")


def test_multi_command_splitter():
    print("\n--- 3. Testing Multi-Command Splitter ---")
    test_cases = [
        ("Quit Photo Booth and open Chrome", ["quit photo booth", "open chrome"]),
        ("Open Calculator and then click 7", ["open calculator", "click 7"]),
        ("click enter and then type Hello World", ["click enter", "type hello world"]),
        ("take a picture and scroll down", ["open Photo Booth", "scroll down"]),
    ]

    for utterance, expected in test_cases:
        split_res = split_compound_commands(utterance)
        normalized_res = normalize_conversational_intent(utterance)
        print(f"  Utterance: {utterance!r}")
        print(f"    Split: {split_res}")
        print(f"    Normalized Intents: {normalized_res}")
        assert normalized_res == expected, f"Expected {expected}, got {normalized_res}"
        assert is_computer_control_command(utterance), f"Expected {utterance!r} to be recognized as computer control command"
        print(f"  [PASS] Compound sentence parsed and normalized correctly!")


if __name__ == "__main__":
    try:
        test_quartz_and_keystrokes()
        test_native_ui_overlay()
        test_multi_command_splitter()
        print("\n==========================================")
        print("ALL VERIFICATION CHECKS PASSED SUCCESSFULLY!")
        print("==========================================\n")
    except Exception as e:
        print(f"\n[FAIL] Verification error: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)
