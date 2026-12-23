#!/usr/bin/env python3
"""Exercise the command client framing against a harmless local fake worker."""

from __future__ import annotations

import json
import os
import socketserver
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLIENT = ROOT / "client" / "kokoro_beast_client.py"
WAV = b"RIFF" + (36).to_bytes(4, "little") + b"WAVE" + b"\x00" * 32


def recv_exact(sock, length):
    chunks = []
    while length:
        data = sock.recv(length)
        if not data:
            raise ConnectionError("client closed")
        chunks.append(data)
        length -= len(data)
    return b"".join(chunks)


class Handler(socketserver.BaseRequestHandler):
    def handle(self):
        size = struct.unpack("!I", recv_exact(self.request, 4))[0]
        request = json.loads(recv_exact(self.request, size))
        assert request["text"] == "Hello from the test."
        assert request["speed"] == 1.0
        header = json.dumps({"ok": True, "bytes": len(WAV)}).encode()
        self.request.sendall(struct.pack("!I", len(header)) + header + WAV)


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True


class ClientProtocolTests(unittest.TestCase):
    def test_client_receives_and_writes_wav(self):
        with Server(("127.0.0.1", 0), Handler) as server, tempfile.TemporaryDirectory() as work:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            source = Path(work) / "input.txt"
            output = Path(work) / "output.wav"
            source.write_text("Hello from the test.", encoding="utf-8")
            env = os.environ | {
                "KOKORO_TUNNEL_HOST": "127.0.0.1",
                "KOKORO_TUNNEL_PORT": str(server.server_address[1]),
            }
            completed = subprocess.run(
                [sys.executable, str(CLIENT), "--input", str(source), "--output", str(output), "--speed", ""],
                env=env,
                text=True,
                capture_output=True,
                check=False,
            )
            server.shutdown()
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertEqual(output.read_bytes(), WAV)


if __name__ == "__main__":
    unittest.main()
