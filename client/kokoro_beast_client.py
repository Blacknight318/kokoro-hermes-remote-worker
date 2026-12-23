#!/usr/bin/env python3
"""Hermes command-provider client for the private remote Kokoro tunnel."""

from __future__ import annotations

import argparse
import json
import os
import socket
import struct
import sys
import tempfile
from pathlib import Path

HOST = os.environ.get("KOKORO_TUNNEL_HOST", "127.0.0.1")
PORT = int(os.environ.get("KOKORO_TUNNEL_PORT", "18765"))
MAX_TEXT_BYTES = 20_000
MAX_HEADER_BYTES = 65_536
MAX_AUDIO_BYTES = 100_000_000


def receive_exact(sock: socket.socket, length: int) -> bytes:
    chunks: list[bytes] = []
    while length:
        chunk = sock.recv(length)
        if not chunk:
            raise ConnectionError("Kokoro worker closed the connection")
        chunks.append(chunk)
        length -= len(chunk)
    return b"".join(chunks)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--voice", default="af_heart")
    parser.add_argument("--speed", default="1.0")
    parser.add_argument("--timeout", type=float, default=90.0)
    args = parser.parse_args()

    try:
        # Hermes may expand an unset {speed} placeholder as an empty argument.
        speed = float(args.speed) if str(args.speed).strip() else 1.0
    except ValueError as exc:
        raise ValueError("speed must be a number") from exc
    if not 0.25 <= speed <= 4.0:
        raise ValueError("speed must be between 0.25 and 4.0")

    text = Path(args.input).read_text(encoding="utf-8").strip()
    if not text:
        raise ValueError("input text is empty")

    request = json.dumps(
        {"text": text, "voice": args.voice, "speed": speed},
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    if len(request) > MAX_TEXT_BYTES:
        raise ValueError("input exceeds the configured Kokoro request size")

    with socket.create_connection((HOST, PORT), timeout=args.timeout) as sock:
        sock.settimeout(args.timeout)
        sock.sendall(struct.pack("!I", len(request)) + request)
        header_length = struct.unpack("!I", receive_exact(sock, 4))[0]
        if not 0 < header_length <= MAX_HEADER_BYTES:
            raise ValueError("invalid response header length")
        header = json.loads(receive_exact(sock, header_length))
        if not header.get("ok"):
            raise RuntimeError(str(header.get("error", "Kokoro worker error")))
        audio_length = header.get("bytes")
        if not isinstance(audio_length, int) or not 44 <= audio_length <= MAX_AUDIO_BYTES:
            raise ValueError("invalid audio length from Kokoro worker")
        wav = receive_exact(sock, audio_length)

    if wav[:4] != b"RIFF" or wav[8:12] != b"WAVE":
        raise ValueError("worker response is not a WAV file")

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{output.name}.", suffix=".tmp", dir=output.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(wav)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, output)
    except BaseException:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"kokoro-beast client: {exc}", file=sys.stderr)
        raise SystemExit(1)
