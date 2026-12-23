---
title: "Kokoro TTS on the Beast: Persistent, Private, and Much Less Painful"
description: "Move Hermes readback to a persistent CPU-only Kokoro worker on a separate machine without exposing a TTS port to the network."
date: 2026-12-23 11:30:00 -0600
categories: [Blogging]
tags: [hermes, kokoro, tts, ssh, systemd, self-hosted, ai]
---

## Why?

I like having text-to-speech available for long responses, technical articles, and the occasional time when staring at another terminal window is just not the answer. The first attempt at running Kokoro from Hermes worked, but it had one very annoying behavior: it loaded the model again and again.

That is fine for a one-off command line test. It is not fine when a reply is split into several sentences and each one pays the model-startup tax. The result was slow readback, timeouts, and a lot of waiting for a fairly small amount of audio.

The fix was not really “make Kokoro faster.” The fix was to stop throwing the loaded model away.

This post walks through moving Kokoro onto another machine I call **Beast**, keeping it loaded in memory, and making it available to Hermes through a private SSH tunnel. Beast is CPU-only in this case. No Nvidia card, no CUDA magic, and that is perfectly fine.

## The layout

```text
Hermes Gateway
    |
    |  local-only SSH forward: 127.0.0.1:18765
    v
SSH (dedicated key + pinned host key)
    |
    v
Beast
    |
    |  loopback-only Kokoro worker: 127.0.0.1:8765
    v
Persistent Kokoro model
```

The important part here is what is *not* present: there is no Kokoro port exposed to the LAN or the Internet. The TTS worker only listens on Beast's loopback interface, and Hermes only talks to its own loopback interface. SSH carries the traffic between them.

## Here there be dragons

The first version of this setup installed a current CUDA-flavored PyTorch package. That was a bad fit for two reasons:

1. Beast does not have an Nvidia card.
2. The Kokoro English text-processing dependency chain currently expects `torch.jit.script`, which is no longer available in PyTorch 2.16.

The symptom looked like this:

```text
AttributeError: module 'torch.jit' has no attribute 'script'
```

The practical fix was to use a CPU build of PyTorch below 2.16. On this install, `2.14.1+cpu` was the working answer.

Before continuing, verify the runtime you actually have:

```bash
python - <<'PY'
import torch
print("Torch:", torch.__version__)
print("CUDA:", torch.cuda.is_available())
print("torch.jit.script available:", hasattr(torch.jit, "script"))
assert hasattr(torch.jit, "script")
PY
```

On Beast the useful result was:

```text
Torch: 2.14.1+cpu
CUDA: False
torch.jit.script available: True
```

If you are on CPU-only hardware, do not set `KOKORO_DEVICE=cuda`. Let Kokoro run on the CPU and focus on keeping the model alive between requests.

## The persistent worker

The worker is a small Python process that loads `KPipeline` once, listens on `127.0.0.1:8765`, accepts a JSON request, and sends WAV data back. The request contains the text, voice, and speed. The worker should not be a public web service and does not need to be.

A short local request proved the worker was producing valid audio:

```text
Wrote test.wav: 302444 bytes in 4.01s
RIFF (little-endian) data, WAVE audio, Microsoft PCM, 16 bit, mono 24000 Hz
```

After the model was already loaded, the systemd-managed request completed in about 0.78 seconds. That is the benefit we wanted: the slow model initialization happens once rather than once per sentence.

### Make it survive logout

A manually launched worker is useful for testing but not for readback that should be available tomorrow. I used a user systemd unit on Beast:

```ini
[Unit]
Description=Persistent Kokoro TTS worker
After=network.target

[Service]
Type=simple
WorkingDirectory=%h/kokoro-tts
Environment=PYTHONUNBUFFERED=1
ExecStart=%h/kokoro-tts/.venv/bin/python %h/kokoro-tts/kokoro_worker.py
Restart=always
RestartSec=3

[Install]
WantedBy=default.target
```

Enable it and keep the user service alive after logout:

```bash
systemctl --user daemon-reload
systemctl --user enable --now kokoro-tts.service
sudo loginctl enable-linger "$USER"
```

Then check the two things that matter:

```bash
systemctl --user status kokoro-tts.service --no-pager
ss -ltn | grep 8765
```

The listener should look like this, not `0.0.0.0`:

```text
127.0.0.1:8765
```

## The private connection back to Hermes

The gateway machine needs a dedicated SSH key, a pinned host key, and a restricted remote `authorized_keys` entry. This is worth doing even on a trusted home network. A TTS process should not quietly become another service available to every device that happens to connect to Wi-Fi.

The remote key can be restricted to forwarding and to the one local port it needs:

```text
restrict,port-forwarding,permitopen="127.0.0.1:8765" ssh-ed25519 AAAA... hermes-kokoro-beast
```

On Hermes, the tunnel runs as another user-level systemd service:

```ini
[Unit]
Description=Private SSH tunnel to Beast Kokoro worker
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
ExecStart=/usr/bin/ssh -N -L 127.0.0.1:18765:127.0.0.1:8765 beast-kokoro
Restart=always
RestartSec=5

[Install]
WantedBy=default.target
```

The matching SSH host entry uses a dedicated identity and refuses unknown host keys:

```sshconfig
Host beast-kokoro
    HostName BEAST-IP-ADDRESS
    User YOUR-USER
    IdentityFile ~/.ssh/id_ed25519_kokoro_beast
    IdentitiesOnly yes
    StrictHostKeyChecking yes
    UserKnownHostsFile ~/.ssh/known_hosts
    ServerAliveInterval 30
    ServerAliveCountMax 3
    ExitOnForwardFailure yes
```

Once started, Hermes has a private local endpoint at `127.0.0.1:18765`. That is all the client script ever needs to know.

## A boring client is a good client

Hermes supports a command-based TTS provider. The trick is that the command must be a lightweight client, not a new copy of Kokoro that starts from scratch each time.

The client does four jobs:

- Read the text Hermes provides.
- Send it through the local SSH-forwarded connection.
- Verify that the answer is a WAV file.
- Write the audio output atomically where Hermes expects it.

One small gotcha: Hermes may leave the `{speed}` placeholder empty when a UI does not specify playback speed. The client needs to treat an empty value as `1.0`, otherwise a perfectly good worker fails with an argument-parsing error. Little details like that are why testing from the actual gateway matters.

Hermes is configured to call the client rather than the worker:

```yaml
tts:
  provider: kokoro
  providers:
    kokoro:
      type: command
      command: /path/to/kokoro_beast_client.py --input {input_path} --output {output_path} --voice {voice} --speed {speed}
      voice: af_heart
      output_format: wav
      timeout: 90
      max_text_length: 900
```

Use `hermes config set` rather than hand-editing the configuration file. It avoids YAML surprises and lets the gateway apply the update correctly.

## Verify the whole chain

There are a few stages worth testing separately:

1. **Worker test on Beast** — valid WAV returned from `127.0.0.1:8765`.
2. **Tunnel test on Hermes** — valid WAV returned through `127.0.0.1:18765`.
3. **Hermes provider test** — Hermes invokes the command provider and receives valid WAV audio.
4. **Actual client playback** — test a multi-paragraph response in Desktop, WebUI, or mobile readback.

The first three tests confirmed a valid 24 kHz mono WAV all the way through the private tunnel. The last test still matters because successfully creating audio is not the same thing as proving that every UI plays it once, in order, and without cutting off the end.

## Project files

The reusable worker, client, service templates, and setup notes are available at [the companion repository](REPO_URL). Replace `REPO_URL` with the final GitHub URL before publishing this post.

## In closing

CPU-only Kokoro is not going to outrun a high-end GPU. That was never the goal here. The big win came from treating it like a service instead of a disposable command: load it once, keep it warm, keep it private, and let a small client ask for audio when needed.

The outcome is a much more reasonable local TTS path without putting another unauthenticated port on the network. If you have a spare machine and a desire to keep the audio side of your AI setup in-house, this is a nice way to do it.

If you found this post helpful, please consider buying me a coffee. Till next time, fair winds and following seas.
