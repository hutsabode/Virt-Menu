"""Lets another computer call home: Connect puts MeshCentral's agent on it, tied to one of the person's own MeshCentral servers. No GTK here.

The agent connects out to the server and keeps that line open. So the computer can be reached from anywhere, and no port has to be opened at its end. The way through SSH that
Connect uses for everything else needs a computer that can be reached from here.

virtual-virtman fetches the agent and its settings from the server and sends them through SSH as a part, see ssh_there.put_part(). The other computer downloads nothing itself. That
has two reasons: virtual-virtman already knows the server's certificate, also one that nobody vouches for, and a computer that can't reach the server gets a clear answer instead of
a download that hangs."""
import base64
import hashlib
import threading
import time
import urllib.parse

from . import mesh, mesh_screen_check
from .mesh import MeshError

FOLDER = "/usr/local/lib/virtmenu/mesh"         # there. Only the installer. The agent copies itself to /usr/local/mesh_services, from where it also updates itself
# MeshCentral's own numbers for its Linux agents, by what "uname -m" says there
KINDS = {"x86_64": 6, "i686": 5, "i386": 5, "aarch64": 26, "armv7l": 25, "armv6l": 25, "riscv64": 45}
GROUP = "virtual-virtman"                       # the device group that is offered when the server has none
OLD_NAME = "Virt Menu"                          # what it was until version 1.100. A server that has that group keeps using it
HOME_BY = 40                                    # seconds in which a new agent should have reached its server. It takes about five

# What runs there as root. The agent has an installer of its own, which knows systemd and the older ways to start a service. This only decides whether it may run, and says in
# words what went wrong, because the installer ends with 0 in any case. "off" removes nothing that belongs to another server.
SCRIPT = f"""#!/bin/sh
# Written by virtual-virtman. on: install the MeshCentral agent beside this file. replace: the same, also in place of one that belongs to another server. off: remove it.
cd {FOLDER} || exit 1
says() {{ sed -n "s/^$2=//p" "$1" | tr -d '\\r' | head -n 1; }}
name=$(says meshagent.msh meshServiceName)
name=${{name:-meshagent}}
mine=$(says meshagent.msh ServerID)
there=""
for f in /usr/local/mesh_services/"$name"/*.msh /usr/local/mesh_services/*/"$name"/*.msh; do
    [ -f "$f" ] && there=$f && break
done
[ -n "$there" ] && theirs=$(says "$there" ServerID) || theirs=""
case "$1" in
on|replace)
    if [ -n "$there" ] && [ "$theirs" != "$mine" ] && [ "$1" = on ]; then
        echo "It already calls home to another MeshCentral server ($(says "$there" MeshServer)). Nothing was changed. Tick the replacement to connect it to yours instead." >&2
        exit 3
    fi
    # One of the same server stays as it is. Its group is changed on the server, see Home.arrived()
    if [ -z "$there" ] || [ "$theirs" != "$mine" ]; then
        ./meshagent -fullinstall --copy-msh=1 || exit 1
    fi
    if command -v systemctl >/dev/null; then
        # Our restart rule, beside the agent's own service: see RULE in mesh_screen_check.py
        mkdir -p "/etc/systemd/system/$name.service.d" && cat >"/etc/systemd/system/$name.service.d/virtual-virtman.conf" <<'RULE'
{mesh_screen_check.RULE_TEXT}RULE
        systemctl daemon-reload
        systemctl enable --now "$name" 2>/dev/null
        sleep 1
        systemctl is-active --quiet "$name" || {{ echo "The agent does not start there. systemctl status $name says why." >&2; exit 4; }}
    fi ;;
off)
    if [ -n "$there" ] && [ "$theirs" = "$mine" ]; then
        ./meshagent -fulluninstall --meshServiceName="$name"
        rm -f "/etc/systemd/system/$name.service.d/virtual-virtman.conf"
        rmdir "/etc/systemd/system/$name.service.d" 2>/dev/null     # stays when somebody else has a rule in it
        if command -v systemctl >/dev/null; then systemctl daemon-reload; fi
    fi ;;
esac
exit 0
"""


def fetch(server, page, query):
    """A file from the server's web pages: bytes. The certificate is checked like that of the lasting connection. Raises MeshError."""
    parts = urllib.parse.urlsplit(server.url)
    query = {**query, **({"key": server.key} if server.key else {})}
    line = mesh.safe_line(server.url, server.mark)
    try:
        line.settimeout(60)
        # HTTP/1.0, so that the server neither cuts the file in pieces nor keeps the line open: what comes until the end is the file
        line.sendall(f"GET {parts.path}{page}?{urllib.parse.urlencode(query)} HTTP/1.0\r\nHost: {parts.netloc}\r\nConnection: close\r\n\r\n".encode())
        got = bytearray()
        while piece := line.recv(1 << 16):
            got += piece
    except OSError as e:
        raise MeshError(f"The agent could not be fetched from {parts.hostname}: {e}") from e
    finally:
        line.close()
    head, _gap, body = bytes(got).partition(b"\r\n\r\n")
    lines = head.decode("latin-1").split("\r\n")
    code = (lines[0].split() + ["", ""])[1]
    if code == "401":
        raise MeshError("This server gives its agent only to somebody who is signed in on its web page (its setting lockAgentDownload). Turn that off there, or install the agent from that page.")
    if code != "200":
        raise MeshError(f"The server at {parts.hostname} did not hand out its agent (it answered {code or 'nothing'}).")
    told = next((x.split(":", 1)[1].strip() for x in lines[1:] if x.lower().startswith("content-length:")), "")
    if told.isdigit() and int(told) != len(body):       # half an agent must not get onto a computer
        raise MeshError("The connection to the MeshCentral server broke off while the agent was fetched. Try again.")
    return body


class Home:
    """Where computers shall call: a server and one of its groups. One for a whole round, because the agent is the same for all computers of one kind, and is fetched once."""

    def __init__(self, server, group, replace=False):
        """server: a connected mesh.Server. group: the group's name, and a new one is made when there is none with it. replace: also take over computers that call another server."""
        self.server, self.group, self.replace = server, group.strip() or GROUP, replace
        self.lock, self.files, self.settings = threading.Lock(), {}, b""

    def group_id(self):
        """The group's number on the server. Makes the group if it is new."""
        names = [self.group, OLD_NAME] if self.group == GROUP else [self.group]      # otherwise the computers of one person would be spread over two groups
        for one, name in sorted(self.server.groups.items(), key=lambda g: g[1] != self.group):
            if name in names and self.server.kinds.get(one, 2) == 2:       # 2: for computers with an agent. The other kinds take none
                return one
        got = self.server.ask({"action": "createmesh", "meshname": self.group, "meshtype": 2, "responseid": "virtmenu"}, "createmesh")
        if got.get("result") != "ok" or not got.get("meshid"):
            raise MeshError(f"The server did not make the group {self.group}: {got.get('result') or 'no reason given'}")
        self.server.groups = {**self.server.groups, got["meshid"]: self.group}
        return got["meshid"]

    def part(self, machine):
        """What ssh_there.put_part() needs. machine: the computer's processor, as uname names it."""
        if machine not in KINDS:
            raise MeshError(f"MeshCentral has no agent for its processor ({machine}).")
        with self.lock:                         # several computers are served at once
            if not self.settings:
                got = fetch(self.server, "meshsettings", {"id": self.group_id().split("/")[-1]})
                if b"MeshServer=" not in got or b"ServerID=" not in got:
                    raise MeshError("The server's settings for its agent are not what virtual-virtman knows.")
                self.settings = got.lstrip()
            if machine not in self.files:
                got = fetch(self.server, "meshagents", {"id": KINDS[machine]})
                if not got.startswith(b"\x7fELF"):
                    raise MeshError("What the server handed out is no program for Linux.")
                self.files[machine] = got
        files = {f"{FOLDER}/meshagent": (0o755, self.files[machine]), f"{FOLDER}/meshagent.msh": (0o600, self.settings), f"{FOLDER}/agent.sh": (0o755, SCRIPT.encode())}
        return {"name": "mesh", "title": "Calling home", "version": hashlib.sha256(repr(sorted(files.items())).encode()).hexdigest()[:12], "arch": machine,
                "files": {path: [mode, base64.b64encode(data).decode()] for path, (mode, data) in files.items()},
                "start": [["sh", f"{FOLDER}/agent.sh", "replace" if self.replace else "on"]], "stop": [["sh", f"{FOLDER}/agent.sh", "off"]]}

    def calls_to(self):
        """The address that the agents call, as the server wrote it into their settings."""
        return next((x.partition("=")[2].strip() for x in self.settings.decode("utf-8", "replace").splitlines() if x.startswith("MeshServer=")), "")

    def on_now(self, name=""):
        """The numbers of the computers that are connected to the server, all or those with this name. Its own name (rname) counts as well, because the person can have given it
        another one in MeshCentral."""
        return {i for i, n in list(self.server.nodes.items()) if (n.get("conn") or 0) & mesh.AGENT and
                (not name or name.lower() in {str(n.get(k) or "").split(".")[0].lower() for k in ("rname", "name")})}

    def arrived(self, name, before=frozenset(), wait=HOME_BY):
        """Wait until a computer with this name is connected to the server, and see that it is in the right group. Raises MeshError when none comes, which is the only proof of
        whether calling home works. before: those that were connected already and can't be the one, because two computers can have the same name."""
        until = time.monotonic() + wait
        while not (found := self.on_now(name) - set(before)):
            if time.monotonic() > until:
                break
            time.sleep(.5)
        if len(found) == 1:
            node, group = *found, self.group_id()
            if self.server.nodes[node].get("meshid") != group:      # the server knew it, and keeps such a computer in the group that it had
                self.server.send({"action": "changeDeviceMesh", "nodeids": [node], "meshid": group})
        if found:
            return
        to = self.calls_to()
        if to == "local":
            raise MeshError("Its agent runs, but has not reached the server. The server is set to local networks only, so it finds just the computers of its own network.")
        host = urllib.parse.urlsplit(to).hostname or to
        raise MeshError(f"Its agent runs, but has not reached the server within {wait} seconds. It calls {to}, so that computer has to be able to reach {host}. It goes on trying by itself.")
