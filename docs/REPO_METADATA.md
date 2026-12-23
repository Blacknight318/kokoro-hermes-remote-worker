# Suggested GitHub metadata

**Repository name:** `kokoro-hermes-remote-worker`

**Description:** Persistent, loopback-only Kokoro TTS worker for Hermes through a restricted SSH tunnel.

**Topics:** `kokoro`, `tts`, `hermes`, `ssh`, `systemd`, `self-hosted`, `python`

## Before publishing

- Confirm the staged source contains no real IP addresses, hostnames, usernames, SSH keys, `known_hosts` entries, audio files, or model-cache files.
- Create the repository empty, add this source, and make the first commit.
- Update the `REPO_URL` placeholder in `docs/BLOG_POST.md` to the repository URL.
- Update the `BLOG_POST_URL` placeholder in `README.md` after publishing the post.
- Treat version tags as immutable. Start with `v0.1.0` once the exact files have been tested on a clean host.
