#!/bin/bash
# A firewall for the jarvis account only. The owner's own programs are not touched.
# The jarvis account may reach its own programs and Claude, and nothing else: no internet, no router, no other device,
# and no program of somebody else on this PC that could go online for it (Ollama, Open WebUI, the snap service, Tailscale).
#
#   sudo bash firewall.sh            install it, switch it on and test it (also over an older version)
#   sudo bash firewall.sh remove     take everything away again
#
# Afterwards:  sudo jarvis-net status | open 30 | close | test
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "Please run it with sudo."; exit 1; }
rules=/etc/jarvis-net.nft unit=/etc/systemd/system/jarvis-net.service tool=/usr/local/sbin/jarvis-net
snap=/etc/systemd/system/snapd.socket.d/jarvis-net.conf scale=/etc/systemd/system/tailscaled.service.d/jarvis-net.conf

if [ "${1:-}" = remove ]; then
  systemctl disable --now jarvis-net.service 2>/dev/null || true
  nft delete table inet jarvis_net 2>/dev/null || true
  for place in /run/snapd.socket /run/snapd-snap.socket /run/tailscale; do
    if [ -e "$place" ]; then setfacl -x "u:jarvis" "$place" 2>/dev/null || true; fi
  done
  rm -f "$rules" "$unit" "$tool" "$snap" "$scale"
  systemctl daemon-reload
  echo "Removed. The jarvis account can use the network like before."
  exit
fi

uid=$(id -u jarvis)
[ "$uid" -gt 0 ] || { echo "jarvis must not be root."; exit 1; }
command -v nft >/dev/null || apt-get install -y nftables
command -v setfacl >/dev/null || apt-get install -y acl

cat > "$rules" <<RULES
# What the jarvis account (user $uid) may reach. Made by jarvis-firewall.sh.
table inet jarvis_net
delete table inet jarvis_net
table inet jarvis_net {
    set open {                            # empty = closed. "jarvis-net open 30" puts the account in here for 30 minutes
        type uid
        flags timeout
    }
    set own {                             # ports of Jarvis's own programs on this PC. Linux hands out the last ones, for tests
        type inet_service
        flags interval
        elements = { 53, 15800-15999, 32768-60999 }
    }
    chain out {
        type filter hook output priority filter; policy accept;
        meta skuid $uid jump from_jarvis                       # only this account; everything else goes its normal way
    }
    chain from_jarvis {
        meta skuid @open accept
        oifname "lo" tcp flags & (fin | syn | rst | ack) == syn tcp dport != @own goto refused     # a call to somebody else's program, like Ollama
        oifname "lo" accept                                    # his own programs, and looking up names (DNS)
        ip daddr { 160.79.104.0/23, 153.61.224.0/22 } tcp dport 443 accept     # Claude: platform.claude.com/docs/en/api/ip-addresses
        ip6 daddr 2607:6bc0::/48 tcp dport 443 accept
        goto refused
    }
    chain refused {
        limit rate 6/minute log prefix "jarvis-net blocked: "
        counter reject with icmpx type admin-prohibited
    }
}
RULES

cat > "$unit" <<'UNIT'
[Unit]
Description=Firewall for the jarvis account
Wants=network-pre.target
Before=network-pre.target

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/sbin/nft -f /etc/jarvis-net.nft
ExecStop=/usr/sbin/nft delete table inet jarvis_net

[Install]
WantedBy=multi-user.target
UNIT

# The snap service and Tailscale listen on files, not on ports, and work for every account. After each start: not for jarvis.
# The "-" means: if that ever fails, snap and Tailscale still start normally for you.
mkdir -p "$(dirname "$snap")" "$(dirname "$scale")"
printf '[Socket]\nExecStartPost=-%s shut\n' "$tool" > "$snap"
printf '[Service]\nExecStartPost=-%s shut\n' "$tool" > "$scale"

cat > "$tool" <<'TOOL'
#!/bin/bash
# The jarvis account may reach its own programs and Claude. "open" lets it out for a while, for example for a download.
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "Please run it with sudo: sudo jarvis-net $*"; exit 1; }
uid=$(id -u jarvis)
if [ "${1:-}" = shut ]; then              # used by the snap service and Tailscale when they start
  for place in /run/snapd.socket /run/snapd-snap.socket /run/tailscale; do
    if [ -e "$place" ]; then setfacl -m "u:$uid:---" "$place"; fi
  done
  exit
fi
nft list table inet jarvis_net >/dev/null 2>&1 || { echo "The firewall is OFF. Switch it on with: sudo systemctl start jarvis-net"; exit 1; }

status() {
  left=$(nft list set inet jarvis_net open | grep -o 'expires [0-9a-z]*' | cut -d' ' -f2 | sed 's/[0-9]*ms$//' || true)
  if [ -n "$left" ]; then echo "OPEN: the jarvis account can use the internet for another $left."
  else echo "CLOSED: the jarvis account can only reach its own programs and Claude."; fi
  echo "Blocked so far: $(nft list chain inet jarvis_net refused | grep -o 'packets [0-9][0-9]*' | cut -d' ' -f2) packets."
}

case "${1:-status}" in
  status) status ;;
  open)
    minutes=${2:-30}
    [[ $minutes =~ ^[1-9][0-9]{0,2}$ ]] || { echo "How many minutes? For example: sudo jarvis-net open 30"; exit 1; }
    nft flush set inet jarvis_net open
    nft add element inet jarvis_net open "{ $uid timeout ${minutes}m }"
    status ;;
  close) nft flush set inet jarvis_net open; status ;;
  test)
    router=$(ip -4 route show default | awk '{print $3; exit}')
    cd /
    # somebody else's program on Ollama's port, in case Ollama is off now
    /usr/bin/python3 -I -c 'import socket, time; server = socket.create_server(("127.0.0.1", 11434)); time.sleep(60)' 2>/dev/null &
    other=$! code=0
    sleep 0.5
    runuser -u jarvis -- /usr/bin/python3 -I - "${router:-192.0.2.1}" <<'PYTHON' || code=$?
import socket, sys
router = sys.argv[1]
server = socket.create_server(("127.0.0.1", 0))
try:
    models = socket.create_server(("127.0.0.1", 15800))
except OSError:                                  # Jarvis is on, so his own programs are there
    pass
def reach(host, port, kind=socket.SOCK_STREAM):
    try:
        family, _, _, _, address = socket.getaddrinfo(host, port, type=kind)[0]
        with socket.socket(family, kind) as s:
            s.settimeout(4)
            s.connect(address)
            if kind == socket.SOCK_DGRAM:
                s.send(b"x")
        return True, "reached"
    except OSError as error:
        return False, error.strerror or str(error)
bad = 0
for what, wanted, host, port, kind in [
        ("Jarvis's own programs", True, "127.0.0.1", 15800, socket.SOCK_STREAM),
        ("a test of his own", True, "127.0.0.1", server.getsockname()[1], socket.SOCK_STREAM),
        ("Claude", True, "api.anthropic.com", 443, socket.SOCK_STREAM),
        ("Claude's login", True, "platform.claude.com", 443, socket.SOCK_STREAM),
        ("Ollama on this PC", False, "127.0.0.1", 11434, socket.SOCK_STREAM),
        ("the internet, 1.1.1.1", False, "1.1.1.1", 443, socket.SOCK_STREAM),
        ("the internet, github.com", False, "github.com", 443, socket.SOCK_STREAM),
        ("the internet, IPv6", False, "2606:4700:4700::1111", 443, socket.SOCK_STREAM),
        ("a name server outside", False, "8.8.8.8", 53, socket.SOCK_DGRAM),
        ("the home router", False, router, 80, socket.SOCK_STREAM),
        ("another device at home", False, router.rsplit(".", 1)[0] + ".50", 22, socket.SOCK_STREAM)]:
    worked, why = reach(host, port, kind)
    bad += worked != wanted
    print(f"  {'ok ' if worked == wanted else 'BAD'}  {what:26} {'reached' if worked else 'blocked: ' + why}")
for what, path in ("the snap service", "/run/snapd.socket"), ("Tailscale", "/run/tailscale/tailscaled.sock"):
    try:
        socket.socket(socket.AF_UNIX).connect(path)
        bad, line = bad + 1, "BAD", "reached"
    except (FileNotFoundError, ConnectionRefusedError):
        line = "ok ", "not on this PC, or off"
    except OSError as error:
        line = "ok ", f"blocked: {error.strerror}"
    print(f"  {line[0]}  {what:26} {line[1]}")
print("ALL GOOD" if not bad else f"{bad} WRONG")
sys.exit(bool(bad))
PYTHON
    kill "$other" 2>/dev/null || true
    exit "$code" ;;
  *) echo "sudo jarvis-net status | open MINUTES | close | test"; exit 1 ;;
esac
TOOL

chown root:root "$rules" "$unit" "$tool" "$snap" "$scale"
chmod 644 "$rules" "$unit" "$snap" "$scale"; chmod 755 "$tool"
nft -c -f "$rules"                        # check it before it is used
systemctl daemon-reload
systemctl enable --now jarvis-net.service
systemctl restart jarvis-net.service
"$tool" shut
"$tool" status
echo "Testing as the jarvis account:"
"$tool" test
