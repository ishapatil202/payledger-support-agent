"""Speech-to-text and text-to-speech for voice mode (OpenAI audio models).

Voice is a pipeline around the same agent used by chat:
    microphone -> transcribe() -> /api/chat (same session) -> speak() per sentence -> speaker
So voice gets the same tools, guardrails, memory, and traces as chat.
"""

import os
import time

from openai import AsyncOpenAI

STT_MODEL = os.getenv("OPENAI_STT_MODEL", "gpt-4o-mini-transcribe")
TTS_MODEL = os.getenv("OPENAI_TTS_MODEL", "gpt-4o-mini-tts")
TTS_VOICE = os.getenv("TTS_VOICE", "coral")
TTS_STYLE = "Speak as a warm, calm, professional customer support agent. Natural pace, clear numbers."

# No transcription prompt: with near-silent audio the model can echo the prompt back
# as if the customer said it (seen in testing), and accuracy was already good without it.


def _client() -> AsyncOpenAI:
    return AsyncOpenAI(api_key=os.getenv("OPENAI_API_KEY", ""), timeout=30, max_retries=1)


async def transcribe(audio: bytes, filename: str, content_type: str) -> dict:
    started = time.perf_counter()
    result = await _client().audio.transcriptions.create(
        model=STT_MODEL, file=(filename, audio, content_type))
    return {"text": result.text.strip(), "latency_ms": round((time.perf_counter() - started) * 1000),
            "model": STT_MODEL}


async def speak(text: str) -> tuple[bytes, int]:
    started = time.perf_counter()
    response = await _client().audio.speech.create(
        model=TTS_MODEL, voice=TTS_VOICE, input=text, instructions=TTS_STYLE, response_format="mp3")
    return response.content, round((time.perf_counter() - started) * 1000)
