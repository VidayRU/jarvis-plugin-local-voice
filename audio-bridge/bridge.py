#!/usr/bin/env python3
"""Аудио-мост YaJarvis: STT (GigaAM) + TTS (Supertonic) -> JSON для Lua-плагина.

Эндпоинты:
  GET  /health -> {"ok": true}
  POST /stt    {"audio_b64": "<wav 16k mono>"} -> {"text": "..."}
  POST /tts    {"text": "...", "voice": "F1", "speed": 1.0}
               -> {"audio_b64": "<s16le mono 24000>", "rate": 24000}
"""
import base64
import io
import json
import logging
import os
import subprocess
import tempfile
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

log = logging.getLogger("audio-bridge")

GIGAAM_ROOT = os.environ.get("GIGAAM_DOWNLOAD_ROOT", "/app/.cache/gigaam")
GIGAAM_MODEL = os.environ.get("GIGAAM_MODEL_NAME", "v3_e2e_rnnt")
TTS_URL = os.environ.get("TTS_URL", "http://supertonic-tts:9150")
DEFAULT_VOICE = os.environ.get("DEFAULT_VOICE", "F1")
OUT_RATE = 24000
MAX_BODY = 8 * 1024 * 1024  # 8 МБ

_model = None
_model_lock = threading.Lock()
_tts_lock = threading.Lock()


def get_model():
    global _model
    with _model_lock:
        if _model is None:
            import gigaam
            log.info("loading GigaAM %s ...", GIGAAM_MODEL)
            _model = gigaam.load_model(GIGAAM_MODEL, device="cpu", download_root=GIGAAM_ROOT)
            log.info("GigaAM loaded")
        return _model


def do_stt(payload: bytes):
    data = json.loads(payload)
    audio_b64 = data.get("audio_b64")
    if not audio_b64:
        return {"text": "", "error": "no audio_b64"}
    wav = base64.b64decode(audio_b64)
    if len(wav) < 1000:
        return {"text": "", "error": "audio too short"}
    model = get_model()
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
        f.write(wav)
        path = f.name
    # Диагностика: параметры WAV + копия последнего аудио.
    try:
        import wave as _wave
        w = _wave.open(path, "rb")
        log.info("stt wav: %d ch, %d Hz, %d bit, %.2f s",
                 w.getnchannels(), w.getframerate(), w.getsampwidth() * 8,
                 w.getnframes() / float(w.getframerate()))
        w.close()
        with open("/tmp/stt_last.wav", "wb") as g:
            g.write(wav)
    except Exception:  # noqa: BLE001
        log.exception("wav probe failed")
    try:
        with _model_lock:
            result = model.transcribe(path)
        text = getattr(result, "text", result)
        text = (text or "").strip()
        log.info("stt: %r (%d bytes)", text, len(wav))
        return {"text": text}
    except Exception as e:  # noqa: BLE001
        log.exception("stt failed")
        return {"text": "", "error": str(e)}
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def do_tts(payload: bytes):
    try:
        data = json.loads(payload)
    except Exception:  # noqa: BLE001
        return {"error": "bad json"}
    text = (data.get("text") or "").strip()
    if not text:
        return {"error": "empty text"}
    voice = (data.get("voice") or DEFAULT_VOICE).strip() or DEFAULT_VOICE
    speed = float(data.get("speed") or 1.0)
    body = json.dumps({
        "model": "supertonic",
        "input": text,
        "voice": voice,
        "response_format": "wav",
        "speed": speed,
    }).encode()
    with _tts_lock:
        try:
            req = urllib.request.Request(
                TTS_URL + "/v1/audio/speech",
                data=body,
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=40) as resp:
                wav = resp.read()
            # WAV -> s16le mono OUT_RATE через ffmpeg
            proc = subprocess.run(
                ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error",
                 "-i", "pipe:0", "-f", "s16le", "-acodec", "pcm_s16le",
                 "-ar", str(OUT_RATE), "-ac", "1", "pipe:1"],
                input=wav, capture_output=True, timeout=40,
            )
            if proc.returncode != 0 or not proc.stdout:
                return {"error": "ffmpeg: " + proc.stderr.decode("utf-8", "replace")[:200]}
            pcm = proc.stdout
            log.info("tts: %r -> %d bytes pcm", text[:60], len(pcm))
            return {"audio_b64": base64.b64encode(pcm).decode(), "rate": OUT_RATE}
        except Exception as e:  # noqa: BLE001
            log.exception("tts failed")
            return {"error": str(e)}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):  # тише
        log.info("%s %s", self.address_string(), fmt % args)

    def _send(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/health":
            self._send(200, {"ok": True})
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > MAX_BODY:
            self._send(400, {"error": "bad content length"})
            return
        payload = self.rfile.read(length)
        if self.path == "/stt":
            self._send(200, do_stt(payload))
        elif self.path == "/tts":
            self._send(200, do_tts(payload))
        else:
            self._send(404, {"error": "not found"})


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    # Модель грузим сразу, чтобы первый реальный запрос не ждал.
    try:
        get_model()
    except Exception:  # noqa: BLE001
        log.exception("preload failed, will retry on first request")
    server = ThreadingHTTPServer(("0.0.0.0", 8095), Handler)
    log.info("audio-bridge listening on :8095")
    server.serve_forever()


if __name__ == "__main__":
    main()