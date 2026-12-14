# Copyright (C) 2026 PokerPilot contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Voice input: faster-whisper transcriber + /api/transcribe router.

Self-contained — removing the feature is: delete this file, drop
`include_router(voice.router)` and `faster-whisper` from requirements.
"""
from __future__ import annotations

import os
import tempfile

import numpy as np
from fastapi import APIRouter, File, HTTPException, Request, UploadFile

from app.ratelimit import RateLimiter, client_key

router = APIRouter()

_model = None


def _decode_pcm16k(path: str) -> np.ndarray:
    """Decode any audio container to mono float32 @16kHz via PyAV.

    Bypasses faster-whisper's decode_audio, whose av.open kwargs are
    incompatible with newer PyAV versions.
    """
    import av

    resampler = av.AudioResampler(format="flt", layout="mono", rate=16000)
    chunks = []
    with av.open(path, mode="r") as container:
        for frame in container.decode(audio=0):
            chunks.extend(f.to_ndarray().ravel() for f in resampler.resample(frame))
        chunks.extend(f.to_ndarray().ravel() for f in resampler.resample(None))
    if not chunks:
        return np.zeros(0, dtype=np.float32)
    return np.concatenate(chunks).astype(np.float32)


def _get_model():
    global _model
    if _model is None:
        from faster_whisper import WhisperModel

        name = os.getenv("WHISPER_MODEL", "base")
        # default CPU — ctranslate2 CUDA init can crash hard (no catchable
        # exception) on machines without a matching CUDA runtime; opt in
        # with WHISPER_DEVICE=cuda
        device = os.getenv("WHISPER_DEVICE", "cpu")
        _model = WhisperModel(
            name,
            device=device,
            compute_type="float16" if device == "cuda" else "int8",
        )
    return _model


def transcribe(path: str) -> str:
    # no vad_filter — its onnxruntime dependency segfaults on this machine
    segments, _ = _get_model().transcribe(
        _decode_pcm16k(path), beam_size=1
    )
    return " ".join(s.text.strip() for s in segments).strip()


# unauthenticated endpoint — bound the upload so one POST can't
# swallow memory/disk; nginx enforces the same ceiling in prod
_MAX_AUDIO_BYTES = 20 * 1024 * 1024

# ...and bound the CALLS — every request is a CPU-heavy whisper run, so
# per-IP tokens keep a script from melting the box (0 disables)
_transcribe_rl = RateLimiter(
    "RATE_TRANSCRIBE_RPM", "RATE_TRANSCRIBE_BURST", 60, 20
)


@router.post("/api/transcribe")
async def transcribe_audio(
    request: Request, audio: UploadFile = File(...)
) -> dict:
    if not _transcribe_rl.allow(client_key(request)):
        raise HTTPException(429, "Slow down — too many transcriptions.")
    data = await audio.read(_MAX_AUDIO_BYTES + 1)
    if len(data) > _MAX_AUDIO_BYTES:
        raise HTTPException(413, "Audio too large — keep it under 20 MB.")
    suffix = os.path.splitext(audio.filename or "")[1] or ".webm"
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            suffix=suffix, delete=False
        ) as tmp:
            tmp.write(data)
            tmp_path = tmp.name
        text = transcribe(tmp_path)
    finally:
        if tmp_path:
            os.unlink(tmp_path)
    if not text:
        raise HTTPException(422, "No speech detected")
    return {"text": text}
