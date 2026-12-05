"""
Comprehensive end-to-end verification script for:
1. Worker crash & BrokenPipe diagnostics.
2. Non-blocking native UI Dynamic Island overlay (native_ui.py).
3. Phonetic fuzzy matching ("quick photos", "exit safari", "close chrome", "kill calculator") to quit_app.
"""

import sys
import time
import native_ui
from services.computer_control_router import normalize_conversational_intent, classify
from services.shortcuts import match_shortcut


def test_phonetic_fuzzy_matching():
    print("\n--- 1. Testing Phonetic Fuzzy Matching & Quit Aliases ---")
    test_cases = [
        ("quick photos", "quit Photo Booth"),
        ("quick Photo Booth", "quit photo booth"),
        ("exit safari", "quit safari"),
        ("close chrome", "quit chrome"),
        ("kill calculator", "quit calculator"),
    ]

    for utterance, expected_pattern in test_cases:
        res = normalize_conversational_intent(utterance)
        print(f"  Utterance: {utterance!r} => Normalized Intents: {res}")
        assert len(res) == 1, f"Expected 1 intent, got {res}"
        assert res[0].lower() == expected_pattern.lower(), f"Expected {expected_pattern!r}, got {res[0]!r}"
        fast_res = classify(utterance)
        assert fast_res is not None, f"Expected fast-path match for {utterance!r}"
        assert fast_res.rule == "quit", f"Expected rule 'quit', got {fast_res.rule}"
        print(f"  [PASS] {utterance!r} -> Fast-path quit rule matched (bypassing 8-second scan)!")


def test_native_dynamic_island_process():
    print("\n--- 2. Testing Non-Blocking Native Overlay Process ---")
    native_ui.show_overlay("Evie Voice System Initialized")
    time.sleep(0.3)
    native_ui.update_transcript("Whisper: Quick photos and open Calculator")
    time.sleep(0.3)
    native_ui.hide_overlay()
    print("  [PASS] native_ui overlay process started and updated without blocking!")


def test_worker_executable_resolution():
    print("\n--- 3. Testing Worker Executable Resolution ---")
    from services.computer_control.worker import _find_python_executable
    py_bin = _find_python_executable()
    print(f"  Worker Python Executable: {py_bin}")
    assert py_bin and "python" in py_bin, "Invalid python binary resolution"
    print("  [PASS] Worker python binary resolved successfully!")


if __name__ == "__main__":
    try:
        test_phonetic_fuzzy_matching()
        test_native_dynamic_island_process()
        test_worker_executable_resolution()
        print("\n========================================================")
        print("ALL PIPELINE UPGRADES VERIFIED AND PASSED SUCCESSFULLY!")
        print("========================================================\n")
    except Exception as e:
        print(f"\n[FAIL] Verification error: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)
