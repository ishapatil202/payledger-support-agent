"""PayLedger Support Agent API.

Step C skeleton: a health check and a streaming test endpoint, so we can confirm
that Server-Sent Events (SSE) work locally and through Cloud Run before building
the real agent on top.
"""

import asyncio
import json
import os
from typing import Literal

from fastapi import FastAPI, File, HTTPException, Response, UploadFile
from pydantic import BaseModel, Field
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse

from app.agent.runner import run_turn
from app.agent.session import load_session
from app import voice

app = FastAPI(title="PayLedger Support Agent API", version="0.1.0")

# CORS: only the frontend URLs listed in ALLOWED_ORIGINS may call this API from a browser.
allowed_origins = [
    origin.strip()
    for origin in os.getenv("ALLOWED_ORIGINS", "http://localhost:3000").split(",")
    if origin.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
    expose_headers=["X-TTS-Latency-Ms"],
)


@app.get("/")
def root() -> dict:
    """Friendly landing response for anyone who opens the bare API URL."""
    return {
        "service": "PayLedger Support Agent API",
        "health": "/health",
        "docs": "/docs",
    }


@app.get("/health")
def health() -> dict:
    """Simple check that the service is running."""
    return {"status": "ok", "service": "payledger-backend", "version": app.version}


def sse_event(event: str, data: dict) -> str:
    """Format one Server-Sent Event: an event name line, a data line, then a blank line."""
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


@app.get("/api/stream-test")
async def stream_test() -> StreamingResponse:
    """Stream fake tool steps and then words, the same shape the real agent will use."""

    async def generate():
        steps = ["Verifying identity", "Checking account", "Searching policies"]
        for index, label in enumerate(steps):
            yield sse_event("step", {"index": index, "label": label, "status": "running"})
            await asyncio.sleep(0.5)
            yield sse_event("step", {"index": index, "label": label, "status": "done"})

        for word in "Streaming works end to end.".split():
            yield sse_event("token", {"text": word + " "})
            await asyncio.sleep(0.15)

        yield sse_event("done", {})

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        # Tell browsers and proxies not to cache or buffer the stream.
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# ---------- chat ----------

class ChatRequest(BaseModel):
    session_id: str = Field(min_length=8, max_length=64)
    message: str = Field(min_length=1, max_length=2000)
    mode: Literal["chat", "voice"] = "chat"
    faults: list[str] = Field(default_factory=list)  # break-it panel (simulated failures)


@app.post("/api/chat")
async def chat(request: ChatRequest) -> StreamingResponse:
    """Run one turn and stream events: step, token, trace, fallback, done, error."""
    queue: asyncio.Queue = asyncio.Queue()

    def emit(event: str, data: dict) -> None:
        queue.put_nowait((event, data))

    async def run() -> None:
        try:
            await run_turn(request.session_id, request.message, request.mode, emit, set(request.faults))
        finally:
            queue.put_nowait(None)

    task = asyncio.create_task(run())

    async def stream():
        try:
            while (item := await queue.get()) is not None:
                yield sse_event(*item)
        finally:
            if not task.done():  # client disconnected (e.g. voice interruption): stop the agent
                task.cancel()

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/api/session/{session_id}")
async def get_session(session_id: str) -> dict:
    """Conversation history for a session (used when switching between chat and voice)."""
    session = await asyncio.to_thread(load_session, session_id)
    verified = session.get("verified")
    return {
        "history": [{"role": m["role"], "content": m["content"], "mode": m.get("mode")}
                    for m in session["history"]],
        "verified": {k: verified[k] for k in ("admin_name", "company_name", "plan")} if verified else None,
    }


# ---------- voice ----------

MAX_AUDIO_BYTES = 10 * 1024 * 1024


@app.post("/api/transcribe")
async def transcribe(audio: UploadFile = File(...)) -> dict:
    """Speech-to-text for one utterance recorded in the browser."""
    data = await audio.read()
    if not data:
        raise HTTPException(400, "Empty audio")
    if len(data) > MAX_AUDIO_BYTES:
        raise HTTPException(413, "Audio too long")
    try:
        return await voice.transcribe(data, audio.filename or "speech.webm", audio.content_type or "audio/webm")
    except Exception as error:
        raise HTTPException(502, f"Transcription failed: {type(error).__name__}")


class SpeakRequest(BaseModel):
    text: str = Field(min_length=1, max_length=1000)


@app.post("/api/tts")
async def tts(request: SpeakRequest) -> Response:
    """Text-to-speech for one sentence of the agent's answer (MP3)."""
    try:
        audio, latency_ms = await voice.speak(request.text)
    except Exception as error:
        raise HTTPException(502, f"Speech failed: {type(error).__name__}")
    return Response(audio, media_type="audio/mpeg", headers={"X-TTS-Latency-Ms": str(latency_ms)})
