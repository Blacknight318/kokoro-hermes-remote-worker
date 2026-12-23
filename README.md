# Remote Kokoro worker for Hermes

A small, private TTS path for Hermes: run Kokoro once on a trusted CPU host, keep the model loaded with user systemd, and reach it from the Hermes host only through a pinned SSH forward.

This repository intentionally contains **no real hostnames, IP addresses, SSH keys, or credentials**.

## What it solves

A command-based TTS provider that launches Kokoro per sentence pays model startup every time. This design keeps `KPipeline` in one persistent process.

Verified on the reference installation:

- Worker: Python 3.12, `torch 2.14.1+cpu`, `kokoro 0.9.4`.
- Worker listener: `127.0.0.1:8765` only.
- Hermes-side tunnel listener: `127.0.0.1:18765` only.
- First direct synthesis: 4.01 seconds for a 302,444-byte 24 kHz mono WAV.
- Warm systemd synthesis: 0.78 seconds.

## Architecture

```text
Hermes command provider
        |
        v
127.0.0.1:18765  (local SSH forward on Hermes)
        |
        v
SSH: dedicated key + strict host-key verification
        |
        v
127.0.0.1:8765   (Kokoro worker on the remote host)
```

The worker must **never** listen on a LAN address or a public address.

## Prerequisites

- A trusted remote Linux machine with Python 3.10–3.12.
- A Hermes host able to SSH to that machine.
- Python virtual-environment support and the operating-system packages Kokoro needs. On Debian/Ubuntu, start with:

```bash
sudo apt update
sudo apt install -y python3-venv python3-pip espeak-ng ffmpeg
```

Kokoro's English path failed with PyTorch 2.16 because a dependency requires `torch.jit.script`. Pin a compatible CPU build before installing Kokoro:

```bash
python3.12 -m venv ~/.local/share/kokoro-tts/venv
~/.local/share/kokoro-tts/venv/bin/python -m pip install --upgrade pip
~/.local/share/kokoro-tts/venv/bin/python -m pip install \
  --index-url https://download.pytorch.org/whl/cpu 'torch==2.14.1+cpu'
~/.local/share/kokoro-tts/venv/bin/python -m pip install -r requirements.txt
```

Check the required API before starting the worker:

```bash
~/.local/share/kokoro-tts/venv/bin/python - <<'PY'
import torch
print('Torch:', torch.__version__)
print('CUDA:', torch.cuda.is_available())
print('torch.jit.script available:', hasattr(torch.jit, 'script'))
assert hasattr(torch.jit, 'script')
PY
```

For a CPU-only host, leave `KOKORO_DEVICE` unset. Do not set it to `cuda`.

## Install the worker on the remote host

Use a directory such as `~/kokoro-tts`:

```bash
mkdir -p ~/kokoro-tts
cp worker/kokoro_worker.py ~/kokoro-tts/
cp systemd/kokoro-tts.service ~/.config/systemd/user/
chmod 700 ~/kokoro-tts/kokoro_worker.py
```

Adjust the unit file if your virtual environment is somewhere other than `~/kokoro-tts/.venv`. Then start it:

```bash
systemctl --user daemon-reload
systemctl --user enable --now kokoro-tts.service
sudo loginctl enable-linger "$USER"
systemctl --user status kokoro-tts.service --no-pager
ss -ltn | grep 8765
```

Expected listener:

```text
LISTEN ... 127.0.0.1:8765 ...
```

## Lock down SSH forwarding

1. Generate a dedicated key on the Hermes host.
2. Pin the remote host key into `~/.ssh/known_hosts`; do not accept unknown keys automatically.
3. Copy `ssh/config.example` to an appropriate SSH config file and replace its placeholders.
4. Add one restricted public-key line to the remote user's `~/.ssh/authorized_keys`, using `ssh/authorized_keys.example` as the model.

The remote key should allow only forwarding to the worker's loopback endpoint:

```text
restrict,port-forwarding,permitopen="127.0.0.1:8765" ssh-ed25519 AAAA... hermes-kokoro-beast
```

Do not copy a private key, real public key, or `known_hosts` file into a public repository.

## Run the Hermes-side tunnel

Copy `systemd/kokoro-beast-tunnel.service` to `~/.config/systemd/user/`, then:

```bash
systemctl --user daemon-reload
systemctl --user enable --now kokoro-beast-tunnel.service
systemctl --user status kokoro-beast-tunnel.service --no-pager
ss -ltn | grep 18765
```

The `ssh` command uses `-L 127.0.0.1:18765:127.0.0.1:8765`; both exposed ends stay loopback-only.

## Configure Hermes

Copy `client/kokoro_beast_client.py` to a stable private path on the Hermes host and make it executable. It reads `{input_path}`, sends the text to `127.0.0.1:18765`, validates the returned WAV, and atomically writes `{output_path}`.

Configure Hermes with `hermes config set`, not by editing its config file directly. The command-provider value should follow this form:

```text
/path/to/kokoro_beast_client.py --input {input_path} --output {output_path} --voice {voice} --speed {speed}
```

The client treats an empty speed placeholder as `1.0`, because some UI calls omit it. Retain your current TTS provider as rollback until the worker, tunnel, command provider, and actual UI playback all pass.

For a CPU worker, start conservatively with a short request limit. The reference deployment uses `max_text_length: 900`; it can be tuned upward only after measuring the hardware.

## Verify in order

1. Start the worker and request audio directly from `127.0.0.1:8765` on the remote host.
2. Start the tunnel and make the same framed request to `127.0.0.1:18765` on Hermes.
3. Invoke `client/kokoro_beast_client.py` with a text file and confirm the result is a WAV.
4. Switch Hermes to the command provider and test `text_to_speech`.
5. Perform a multi-paragraph readback test in the Desktop/WebUI/mobile client.

A successful tunnel alone is not sufficient evidence that the client UI will play the entire response in order.

## Protocol

Requests use a four-byte big-endian length prefix followed by UTF-8 JSON:

```json
{"text":"Hello.","voice":"af_heart","speed":1.0}
```

The response has a framed JSON header, such as `{"ok":true,"bytes":302444}`, followed by WAV bytes. The format is deliberately small and local; it is not an HTTP service.

## Related writing

The companion blog draft is in [`docs/BLOG_POST.md`](docs/BLOG_POST.md). Its published location will be [Kokoro TTS on the Beast: Persistent, Private, and Much Less Painful](BLOG_POST_URL). Replace `BLOG_POST_URL` after publishing the article. The post contains a separate `REPO_URL` placeholder for this repository.

## License

MIT. Kokoro and its model have their own upstream terms; review them before redistribution.
