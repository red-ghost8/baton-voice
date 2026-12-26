#!/bin/bash
# Installs the owner's side of Jarvis. Run it as yourself, not with sudo.
# It asks for sudo once, to add one sudo rule.
# Run it again at any time to update; your settings and recordings stay.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
app=$HOME/.local/share/jarvis-client      # programs
speech=$HOME/.local/share/jarvis-voice    # speech models. Another place: change it here and in speech.py
[ "$(id -u)" != 0 ] || { echo "Run this without sudo."; exit 1; }

echo "== 1. files"
mkdir -p "$app/bin" "$HOME/.local/bin"
chmod 700 "$app"
cp "$here"/{jarvis.py,speech.py,ears.py,voice.sha256,requirements.txt} "$app/"

echo "== 2. uv, which installs Python 3.11 and the packages"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
curl -fsSL -o "$tmp/uv.tgz" https://github.com/astral-sh/uv/releases/download/0.14.0/uv-x86_64-unknown-linux-gnu.tar.gz
echo "5ef099434875a9c9178db4c6d058b829f9b0619aaf9258ee38dec848acc216b9  $tmp/uv.tgz" | sha256sum -c -
tar xzf "$tmp/uv.tgz" -C "$tmp"
install -m 755 "$tmp/uv-x86_64-unknown-linux-gnu/uv" "$app/bin/uv"
export UV_PYTHON_INSTALL_DIR=$app/python UV_CACHE_DIR=$tmp/cache
[ -x "$app/venv/bin/python" ] || "$app/bin/uv" venv -q --python 3.11 "$app/venv"
# --require-hashes: a package that was changed since we tested is refused
"$app/bin/uv" pip install -q --python "$app/venv/bin/python" --require-hashes -r "$app/requirements.txt"

echo "== 3. speech models"
mkdir -p -m 700 "$speech"
while read -r sum name; do
  echo "$sum  $speech/$name" | sha256sum --status -c - >/dev/null 2>&1 && continue      # already there
  echo "copying $name"
  mkdir -p "$(dirname "$speech/$name")"
  cp "/srv/jarvis/models/voice/$name" "$speech/$name"
  # the source belongs to jarvis, so check what really arrived
  echo "$sum  $speech/$name" | sha256sum --status -c - >/dev/null 2>&1 || { echo "$name is damaged. Stopping."; exit 1; }
done < "$app/voice.sha256"

echo "== 4. the jarvis command"
printf '#!/bin/sh\nexec "%s" -Es "%s" "$@"\n' "$app/venv/bin/python" "$app/jarvis.py" > "$HOME/.local/bin/jarvis"
chmod 755 "$HOME/.local/bin/jarvis"

mkdir -p "$HOME/.local/share/applications"
printf '[Desktop Entry]\nType=Application\nName=Jarvis\nComment=Talk to Jarvis\nExec=%s start\nTerminal=true\nIcon=audio-input-microphone\nCategories=Utility;\n' \
  "$HOME/.local/bin/jarvis" > "$HOME/.local/share/applications/jarvis.desktop"

mkdir -p "$HOME/.config/systemd/user"
cp "$here/jarvis-listen.service" "$HOME/.config/systemd/user/"
systemctl --user daemon-reload

echo "== 5. sudo rule: you may run jarvisd as jarvis, and nothing else"
echo "$USER ALL=(jarvis) NOPASSWD: /srv/jarvis/bin/jarvisd" > "$tmp/rule"
sudo visudo -cf "$tmp/rule"
sudo install -o root -g root -m 440 "$tmp/rule" /etc/sudoers.d/jarvis

echo "== done. The listener is off until you run: jarvis listen on"
command -v jarvis >/dev/null || echo "Open a new terminal, or run: export PATH=\$HOME/.local/bin:\$PATH"
