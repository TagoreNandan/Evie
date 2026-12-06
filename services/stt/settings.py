"""
Voice input settings: ~/.evie/voice_settings.json, e.g. {"speech_input": "whisper", "ptt_mode": "toggle"}.

speech_input: "browser" (default; the Chrome loop, kept until the whisper path is live-validated) or "whisper".
ptt_mode: "hold" (default) or "toggle" (DECISIONS.md #29). Anything unreadable or invalid falls back to the
defaults and reports a code; a setting can never widen what Evie does.
"""
import json
import os
from dataclasses import dataclass
from typing import Optional

from services.stt.ptt import MODES

INPUTS = ("browser", "whisper")


@dataclass(frozen=True)
class VoiceSettings:
    speech_input: str = "browser"
    ptt_mode: str = "hold"
    code: Optional[str] = None                         # why defaults were used, if they were


def settings_path() -> str:
    return os.path.join(os.path.expanduser("~"), ".evie", "voice_settings.json")


def load(path: Optional[str] = None) -> VoiceSettings:
    path = path or settings_path()
    if not os.path.exists(path):
        return VoiceSettings()
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return VoiceSettings(code="VOICE_SETTINGS_UNREADABLE")
    if not isinstance(data, dict):
        return VoiceSettings(code="VOICE_SETTINGS_INVALID")
    speech_input, ptt_mode = data.get("speech_input", "browser"), data.get("ptt_mode", "hold")
    if speech_input not in INPUTS or ptt_mode not in MODES:
        return VoiceSettings(code="VOICE_SETTINGS_INVALID")
    return VoiceSettings(speech_input=speech_input, ptt_mode=ptt_mode)
