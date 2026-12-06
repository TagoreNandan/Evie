"""
Write spikes/stt/prompt.txt: the whisper initial_prompt of Evie's command vocabulary.

    cd ~/Desktop/Evie && python3 spikes/stt/make_prompt.py

Apps: Evie has no fixed allow-list (gate.derive_allowed_apps allows any running or installed app the user names), so
the app names are the built-in apps in /System/Applications plus Finder. Utilities and third-party apps are left out
to stay under whisper.cpp's prompt cap (n_text_ctx / 2 = 224 tokens; it keeps only the LAST tokens). Verbs: one per
fast-path action. Keys: PressKeyName grammar words plus media keys. No test-phrase words are added by hand.
"""
import os

from common import HERE

VERBS = "Open, switch to, quit, close, click, press, type, scroll up, down, left, right, copy, paste, select all, new line."
KEYS = ("Press space, enter, return, tab, escape, delete, backspace, left, right, up, down arrow, "
        "volume up, volume down, mute, play, pause.")

apps = sorted({"Finder"} | {name[:-4] for name in os.listdir("/System/Applications") if name.endswith(".app")},
              key=str.casefold)
prompt = f"{', '.join(apps)}. {VERBS} {KEYS}"
with open(os.path.join(HERE, "prompt.txt"), "w", encoding="utf-8") as f:
    f.write(prompt)
print(f"{len(apps)} apps, {len(prompt.split())} words -> prompt.txt")
