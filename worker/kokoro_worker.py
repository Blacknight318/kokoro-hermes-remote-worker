#!/usr/bin/env python3
"""Persistent, loopback-only Kokoro TTS worker.

Protocol: a 4-byte big-endian JSON request length followed by a UTF-8 JSON
object with text, voice, and speed. The response is a 4-byte big-endian JSON
header length, a JSON header, then WAV bytes.
"""

from __future__ import annotations

import io
import json
import os
import socket
import socketserver
import struct
import sys
import threading
import wave
from typing import Any

import numpy as np
from kokoro import KPipeline

HOST = os.environ.get("KOKORO_HOST", "127.0.0.1")
PORT = int(os.environ.get("KOKORO_PORT", "8765"))
DEFAULT_VOICE = os.environ.get("KOKORO_VOICE", "af_heart")
MAX_REQUEST_BYTES = 20_000
MAX_TEXT_CHARS = 4_000
MAX_HEADER_BYTES = 65_536
SAMPLE_RATE = 24_000

# Loading this once is the point of the worker. Kokoro's English pipeline is
# not safe to synthesize concurrently, so requests serialize at this boundary.
pipeline = KPipeline(lang_code="a", repo_id="hexgrad/Kokoro-82M")
pipeline_lock = threading.Lock()


def recv_exact(sock: socket.socket, length: int) -> bytes:
    chunks: list[bytes] = []
    while length:
        chunk = sock.recv(length)
        if not chunk:
            raise ConnectionError("client closed the connection")
        chunks.append(chunk)
        length -= len(chunk)
    return b"".join(chunks)


def send_json(sock: socket.socket, value: dict[str, Any]) -> None:
    encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    sock.sendall(struct.pack("!I", len(encoded)) + encoded)


def wav_bytes(samples: np.ndarray) -> bytes:
    pcm = np.clip(samples, -1.0, 1.0)
    pcm = (pcm * 32767).astype("<i2")
    out = io.BytesIO()
    with wave.open(out, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(SAMPLE_RATE)
        wav.writeframes(pcm.tobytes())
    return out.getvalue()


def synthesize(request: dict[str, Any]) -> bytes:
    text = request.get("text")
    if not isinstance(text, str) or not text.strip():
        raise ValueError("text must be a non-empty string")
    text = text.strip()
    if len(text) > MAX_TEXT_CHARS:
        raise ValueError(f"text exceeds {MAX_TEXT_CHARS} characters")

    voice = request.get("voice", DEFAULT_VOICE)
    if not isinstance(voice, str) or not voice.strip():
        raise ValueError("voice must be a non-empty string")

    speed = request.get("speed", 1.0)
    if not isinstance(speed, (int, float)) or isinstance(speed, bool):
        raise ValueError("speed must be a number")
    speed = float(speed)
    if not 0.25 <= speed <= 4.0:
        raise ValueError("speed must be between 0.25 and 4.0")

    with pipeline_lock:
        pieces = [audio for _, _, audio in pipeline(text, voice=voice, speed=speed)]
    if not pieces:
        raise RuntimeError("Kokoro returned no audio")
    return wav_bytes(np.concatenate(pieces))


class KokoroHandler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        try:
            request_size = struct.unpack("!I", recv_exact(self.request, 4))[0]
            if not 0 < request_size <= MAX_REQUEST_BYTES:
                raise ValueError("invalid request length")
            request = json.loads(recv_exact(self.request, request_size))
            if not isinstance(request, dict):
                raise ValueError("request must be a JSON object")
            audio = synthesize(request)
            send_json(self.request, {"ok": True, "bytes": len(audio)})
            self.request.sendall(audio)
        except Exception as exc:
            try:
                send_json(self.request, {"ok": False, "error": str(exc)})
            except OSError:
                pass
            print(f"Kokoro request failed: {exc}", file=sys.stderr, flush=True)


class KokoroServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def main() -> int:
    if HOST != "127.0.0.1":
        raise ValueError("KOKORO_HOST must remain 127.0.0.1")
    with KokoroServer((HOST, PORT), KokoroHandler) as server:
        print(f"Kokoro worker listening on {HOST}:{PORT}", flush=True)
        server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
