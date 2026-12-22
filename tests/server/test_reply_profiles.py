"""Opt-in reply voice routing; no live provider calls."""

import asyncio
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException
import pytest

from openjarvis.server.api_routes import (
    SpeechSynthesizeRequest,
    synthesize_speech,
    tts_health,
)


def test_reply_profiles(monkeypatch):
    monkeypatch.setenv("OPENJARVIS_VOICE_JARVIS", "a" * 20)
    monkeypatch.setenv("OPENJARVIS_VOICE_DANIELA", "b" * 20)
    monkeypatch.setenv("ELEVENLABS_API_KEY", "fake")
    state = SimpleNamespace(api_key="test")
    req = SimpleNamespace(app=SimpleNamespace(state=state))

    def speak(alias, text="Hola"):
        body = SpeechSynthesizeRequest(text=text, voice_id=alias)
        return asyncio.run(synthesize_speech(req, body))

    assert asyncio.run(tts_health(req))["voices"] == ["jarvis", "daniela"]
    target = "openjarvis.speech.elevenlabs_tts.ElevenLabsTTSBackend.synthesize"
    with patch(target, return_value=SimpleNamespace(audio=b"mp3")) as synth:
        for alias, expected in [(None, "a"), ("daniela", "b")]:
            assert speak(alias).media_type == "audio/mpeg"
            assert synth.call_args.kwargs["voice_id"] == expected * 20
        with pytest.raises(HTTPException):
            speak("unknown")
        with pytest.raises(HTTPException):
            speak("jarvis", "x" * 1501)
        state.api_key = ""
        with pytest.raises(HTTPException):
            speak("jarvis")
        assert synth.call_count == 2
