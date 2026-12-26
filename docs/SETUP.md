# How it is set up

These are the parts of my own setup, in order. It is not an installer, and nobody has tried it on a second PC yet. Read each command before you run it.

## 1. What you need

- Linux with systemd (mine is Ubuntu 26.04), and root for the setup
- an NVIDIA card with about 16 GB. An RTX 50 card needs a CUDA 12.8 build of llama.cpp or newer
- a headset

```bash
sudo apt install bubblewrap acl nftables git curl libportaudio2
```

## 2. The account

Jarvis gets his own user without root. `enable-linger` keeps a run alive when you log out.

```bash
sudo useradd --system --create-home --home-dir /srv/jarvis --shell /bin/bash jarvis
sudo loginctl enable-linger jarvis
sudo -u jarvis mkdir -p /srv/jarvis/{app,bin,jobs,log,run,trash,projects}
sudo setfacl -R -m u:$USER:rwX,u:jarvis:rwX,d:u:$USER:rwX,d:u:jarvis:rwX /srv/jarvis/projects
```

Then check the wall. This must print nothing. If it shows your files, close your home folder first with `chmod 750 ~`.

```bash
sudo -u jarvis find /home /media /mnt -mindepth 1 -readable 2>/dev/null | head
```

Two rules keep this wall up:
- Your own account never runs anything that `jarvis` can change.
- Your own account never writes to a path that `jarvis` can change. Use `| sudo -u jarvis tee FILE`.

## 3. The code

Put this repository into `/srv/jarvis/app`, owned by `jarvis`. Then, as `jarvis`:

- a Python 3.11 environment in `/srv/jarvis/venv` with `pyyaml`
- `/srv/jarvis/bin/jarvisd`, a small file that starts the server:

```sh
#!/bin/sh
exec /srv/jarvis/venv/bin/python -E /srv/jarvis/app/jarvisd.py "$@"
```

- `config.yaml`: write your own Linux user after `owner:`
- `about-me.md`: copy `about-me.example.md` and change it

## 4. The models

`/srv/jarvis/bin` needs `llama-server` (from the llama.cpp releases) and `llama-swap`.

`/srv/jarvis/models` must be a mount point, because my models are on another drive. A bind mount is enough:

```bash
sudo mount --bind /YOUR/BIG/DRIVE/jarvis-models /srv/jarvis/models
```

The file names are in `llama-swap.yaml`. I use Qwen3.5 4B for Jarvis, and Qwen3.5 9B, Gemma 4 12B, DeepHat V1 7B and Foundation-Sec 1.1 8B as helpers, all as 4-bit GGUF files. Save their checksums, then measure them:

```bash
cd /srv/jarvis/models && sha256sum *.gguf > /srv/jarvis/app/models.sha256
/srv/jarvis/venv/bin/python /srv/jarvis/app/tests/phase1.py
```

## 5. Python for the box

Runs without their own `.venv` use a shared Python in `/srv/jarvis/models/box-python`. Make it with `uv venv`, then `uv pip install --require-hashes -r box-python.txt`. In the box it is read-only.

## 6. Your side: microphone and voice

The speech models go into `/srv/jarvis/models/voice`. `client/voice.sha256` lists the files. Then, in your own account and from your own copy of this repository:

```bash
bash client/install.sh
```

It installs into `~/.local/share/jarvis-client` and adds one sudo rule: you may start `jarvisd` as `jarvis`, and nothing else.

## 7. Claude, if you want it

Log in once as `jarvis` with `claude`. Jarvis starts it without tools, and only when you say "Ask Claude ...". The limit is 30 questions a day.

## 8. The firewall

Do this last, because everything before it needs downloads.

```bash
sudo bash firewall.sh
```

It tests itself and must end with `ALL GOOD`. `sudo jarvis-net open 30` opens it for 30 minutes, `sudo bash firewall.sh remove` takes it away.

## 9. Try it

```bash
jarvis start
```

Say "What is the status?", and end with "Thank you, Jarvis. Bye."

The tests are in `tests/`. The first lines of each file say what it needs.
