"""Authenticated, memory-only PCM transcription. No access to meals or chat."""

import asyncio
import os
import re
import struct
import time

import httpx
from fastapi import HTTPException, Request

from ..database import meter
from ..model import Usage
from . import tencent_asr
from .journal import require, uid
from .storage import identity, today

MAX_BYTES = 44 + 60 * 32000


async def read_audio(req):
    require(req.headers.get("content-type") == "audio/wav", "请使用 WAV 录音", 415)
    data = bytearray()
    async for part in req.stream():
        require(len(data) + len(part) <= MAX_BYTES, "录音不能超过 60 秒", 413)
        data.extend(part)
    n = len(data)
    require(n >= 16044 and n % 2 == 0, "录音太短或格式不正确", 422)
    header = struct.pack(
        "<4sI8sIHHIIHH4sI",
        b"RIFF",
        n - 8,
        b"WAVEfmt ",
        16,
        1,
        1,
        16000,
        32000,
        2,
        16,
        b"data",
        n - 44,
    )
    require(data[:44] == header, "录音格式不正确", 422)
    loud = 0
    for (value,) in struct.iter_unpack("<h", memoryview(data)[44:]):
        if abs(value) > 100:
            loud += 1
            if loud >= 160:
                return bytes(data)
    raise HTTPException(422, "没有听清，请再说一次")


# Single loopback worker. A restart safely probes Tencent again with postpay off.
_exhausted_month = None


async def transcribe(audio, settings):
    global _exhausted_month
    providers = settings.voice_providers if settings else []
    require(providers, "本站模型暂不支持语音转写", 503)
    secret_id = os.getenv("DAYBITES_TENCENT_SECRET_ID")
    secret_key = os.getenv("DAYBITES_TENCENT_SECRET_KEY")
    month = today()[:7]
    if "tencent" in providers and _exhausted_month != month:
        text = await tencent_asr.recognize(audio, secret_id, secret_key)
        if text is not None:
            return {"text": text, "provider": "tencent"}
        _exhausted_month = month
    return await glm(audio, settings)


async def glm(audio, settings):
    key = settings.apiKey.get_secret_value()
    async with httpx.AsyncClient(
        trust_env=False, proxy=os.getenv("DAYBITES_PY_PROXY"), follow_redirects=False
    ) as client:
        response = await client.post(
            "https://llmapi.paratera.com/v1/audio/transcriptions",
            headers={"Authorization": "Bearer " + key},
            data={"model": "GLM-ASR-2512"},
            files={"file": ("audio.wav", audio, "audio/wav")},
            timeout=25,
        )
        response.raise_for_status()
        return response.json()


def register(app, store, token, models):
    recent = {}
    active = set()

    @app.post("/api/voice/transcribe")
    async def voice(req: Request):
        with store.connection() as db:
            owner = identity(db, token(req))["owner"]
        now = time.monotonic()
        hits = [t for t in recent.get(owner, []) if t > now - 60]
        require(
            owner not in active and len(hits) < 10, "语音输入太频繁，请稍后重试", 429
        )
        recent[owner] = [*hits, now]
        active.add(owner)
        try:
            async with asyncio.timeout(35):
                audio = await read_audio(req)
                try:
                    result = await transcribe(audio, models.current)
                except (httpx.HTTPError, ValueError):
                    raise HTTPException(502, "语音识别失败，请重试") from None
                require(isinstance(result, dict), "语音识别失败，请重试", 502)
                if result.get("provider") != "tencent":
                    try:
                        usage = Usage.model_validate(result.get("usage")).model_dump()
                    except ValueError:
                        usage = None
                    with store.transaction() as db:
                        tid = uid()
                        day = today()
                        db.execute(
                            "INSERT INTO turns(owner,id,nonce,digest,day,window_day,result,status) VALUES(?,?,?,?,?,?,?,?)",
                            (owner, tid, tid, "", day, day, "{}", "answered"),
                        )
                        meter(db, owner, tid, [{"stage": "voice", "usage": usage}])
                text = result.get("text")
                require(
                    isinstance(text, str) and re.search(r"[^\W_]", text),
                    "没有听清，请再说一次",
                    422,
                )
                return {"text": text.strip()}
        finally:
            active.discard(owner)
