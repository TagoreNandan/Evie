"""
Write spikes/stt/prompt.txt: the whisper initial_prompt of Evie's command vocabulary.

    cd ~/Desktop/Evie && python3 spikes/stt/make_prompt.py

Apps: Evie has no fixed allow-list (gate.derive_allowed_apps allows any running or installed app the user names), so
the app names are the built-in apps in /System/Applications plus Finder. Utilities and third-party apps are left out
to stay under whisper.cpp's prompt cap (n_text_ctx / 2 = 224 tokens; it keeps only the LAST tokens). Verbs: one per
fast-path action. Keys: PressKeyName grammar words. No test-phrase words are added by hand.

v2 (DECISIONS.md #42): the verbs are short generic command sentences instead of a comma-separated list (whisper copied
the list's commas after the verb, ruling #39), "press" appears once, media keys (refused, #40) are dropped, and the
digit words are added (ruling #24 made "click one" a command). Written and frozen before the #45 held-out set existed.
"""
import os

from common import HERE

COMMANDS = ("Open the app. Switch to the app. Quit the app. Close the window. Click the button. "
            "Press the key. Type the text. Scroll up. Scroll down. Copy. Paste. Select all. Undo. New line.")
KEYS = "Keys are enter, return, tab, space, escape and the left, right, up and down arrows."
NUMBERS = "Numbers are zero one two three four five six seven eight nine."

apps = sorted({"Finder"} | {name[:-4] for name in os.listdir("/System/Applications") if name.endswith(".app")},
              key=str.casefold)
prompt = f"{', '.join(apps)}. {COMMANDS} {KEYS} {NUMBERS}"
with open(os.path.join(HERE, "prompt.txt"), "w", encoding="utf-8") as f:
    f.write(prompt)
print(f"{len(apps)} apps, {len(prompt.split())} words -> prompt.txt")
