#!/usr/bin/python3
"""Sets up a MeshCentral server on this computer, behind the nginx that is here already.

    sudo python3 mesh_setup.py install mesh.example.com     set it up, or go on where it stopped the last time
    sudo python3 mesh_setup.py check mesh.example.com       only look, and say what "install" would do
    sudo python3 mesh_setup.py install mesh.example.com --database existing     the same, with your MySQL or MariaDB
    sudo python3 mesh_setup.py remove                       take the server and its site away. Its data stays
    sudo python3 mesh_setup.py remove --data                the data as well

It goes into /var/www/meshcentral. An install that an older version of this file put into /opt/meshcentral moves there, with its accounts and computers.

Works by itself and as a part of virtual-virtman. It needs nothing but Python, so it can be copied to a computer without virtual-virtman.

The idea, after "NGINX Reverse-Proxy Setup" in MeshCentral's guide: nginx has the ports 80 and 443, the certificate and the encryption.
MeshCentral only listens on 127.0.0.1, and nginx passes on what comes for this one name.

What it is careful about:
- The sites that nginx has now are never written to. The new one is a file of its own, and nginx only reloads after "nginx -t" is content. If it is
  not, the file goes away again.
- When a site for the same name is there already, it is only replaced after a yes, and "remove" puts it back.
- The folder stands beside the web sites, so nobody but MeshCentral's own user can look into it, not even nginx.
- certbot is used as it is here, from Ubuntu or as a snap. A certificate that exists is used, and how it is renewed is not changed.
- Every step looks first whether it is done already, so running it again is safe, for example after the DNS entry was made.
- MeshCentral runs as a user of its own without rights, not as root.
- Linux computers get a newer agent, because the one that this server hands out by itself can't show a Wayland desktop. It is the MeshCentral
  project's own test build, unchanged: our additions to other people's software stay outside of it. What we add is a restart rule and a check for the computers,
  see mesh_screen_check.py. --wayland off takes the older one.
- The accounts and computers are in MeshCentral's built-in database, or in MySQL or MariaDB if the person chooses so: --database existing or new. A
  server moves there with everything in it, after a copy of its data was put aside. A database that holds a MeshCentral already is never written over.
- Nobody can make an account by themselves. Each account has to set up two-step sign-in, unless the person chooses otherwise: --two-step off.
"""
import argparse
import base64
import contextlib
import getpass
import hashlib
import json
import os
import pwd
import re
import secrets
import shutil
import socket
import subprocess
import sys
import time

VERSION = "1.3.3"                               # the MeshCentral that this was tested with
NODE = (22, 21, 1)                              # the oldest Node.js that it runs on
HOME = "/var/www/meshcentral"
OLD = "/opt/meshcentral"                        # where it went until virtual-virtman 1.44
DATA = f"{HOME}/meshcentral-data"
USER = "meshcentral"
UNIT = "/etc/systemd/system/meshcentral.service"
SITE = "/etc/nginx/sites-available/meshcentral"
LINK = "/etc/nginx/sites-enabled/meshcentral"
PROOF = "/var/www/meshcentral-acme"             # where Let's Encrypt looks for the proof that the name is ours
REPLACED = f"{HOME}/.replaced-site.json"        # which site of the person was set aside, so that "remove" can put it back
MOVED = f"{HOME}/.moved"                        # there while the copy in the old place still has to go
CERTBOT = "/etc/letsencrypt"
HOOK = "/etc/letsencrypt/renewal-hooks/deploy/meshcentral-nginx"
MARK = "# Made by Virt Menu's MeshCentral setup."        # only files with this line are ours to change or delete
NAME = re.compile(r"(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")
ACCOUNT = re.compile(r"[A-Za-z0-9._-]{1,64}")


# What the person has to know before they turn it off, here and in virtual-virtman
RISK = "Without it, the password alone opens the server from anywhere on the internet, and with it every computer that has an agent."


# Where MeshCentral keeps its accounts and computers. When its settings name several, it takes the first of these, so the order matters (see db.js there).
KINDS = ("sqlite3", "acebase", "mariadb", "mysql", "postgres", "mongodb")
SQL = {"mysql": "mySQL", "mariadb": "mariaDB"}  # the two that this file can set up, as MeshCentral's guide writes them
SHOWN = {"": "the built-in database", "mysql": "MySQL", "mariadb": "MariaDB", "postgres": "PostgreSQL", "mongodb": "MongoDB", "sqlite3": "SQLite", "acebase": "AceBase"}
NEW_DB = f"{DATA}/new-database.json"            # the sign-in of a database that this file made, until config.json has it
DB_NAME = re.compile(r"[A-Za-z0-9_]{1,64}")     # MeshCentral puts the name into its commands without quotes
# What the person has to know before they turn the updates off, here and in virtual-virtman
LOCKED = ("Security fixes for MeshCentral then don't come either, and the server can be reached from the internet. So allow updates again from time to time. Your agent for Linux "
          "stays in any case: an update of the server doesn't replace it.")
# What the person has to know about each choice, here and in virtual-virtman
KEYS = ("The computers in it only come back if this server also has the keys that it had then: the old meshcentral-data folder. Without them their agents refuse this server. "
        "The accounts work either way.")
BACK = "The built-in database is as it was when the server left it. What was added since then stays behind in MySQL."


# The agent for Linux that MeshCentral 1.3.3 hands out ("legacy-1.2.6") only knows X11. The project's test release of September 2026 can show Wayland, too.
# MeshCentral can be given a list of other agent files (agentDownloads.manifest): it fetches them from this release, compares size and SHA384, and updates the
# computers that have the older agent by itself. Files that are not in the list stay as they are, so Windows and Mac keep theirs.
OLD_AGENT = "legacy-1.2.6"
WAYLAND = "wayland-agents.json"                 # the list, in the data folder
# The same list under another name. This is what a new server gets. A server with the first name was set up when that stood for an agent changed by us. It keeps what it
# has until the person decides, because a computer whose screen goes away may be far from them.
PROJECT = "wayland-agents-project.json"
WAYLAND_AGENTS = {"schemaVersion": 1, "releases": [{"repository": "Ylianst/MeshAgent", "tag": "testing-sep2026", "files": [
    {"filename": name, "asset": name, "size": size, "sha384": mark} for name, size, mark in (
        ("meshagent_x86-64", 4101496, "2ec618fb3dc599fdf35f4f9ca2cc7d2b8eac6f253e95227c4292c0bcd79dbbf7f5cbaf153fa05192f17842fa3c5972af"),
        ("meshagent_aarch64", 3691176, "2a1f4238f70f905fc24b3a4c1e18c9bdf7b5018f1ff538602299142eae1bb79301cf85952675480dd1b6474220b14a62"),
        ("meshagent_armhf", 3442360, "da7ca8499ebd0583f479fa4f0f784161bc443f75f0cfa6e7254cff222c25cb4646d0adbff5723beb9f82c8b67c444b8c"))]}]}
# Until 1.125.0 there was an agent here that we had changed. It isn't handed out any more, because we leave other people's programs as they are. A server that has it in
# the folder "agents" of its data goes on with it, and nothing here touches it, until the person chooses another one. MeshCentral hands out what is in there before anything else.
# The check for a computer whose screen stays away. The server hands it out at /c, so that one short line in MeshCentral's Terminal can fetch and run it there.
# It is a file beside this one, or inside of it in the script that works by itself.
CHECK = ""
CHECK_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mesh_screen_check.py")
PUBLIC = f"{HOME}/meshcentral-web/public"       # what is in here is on the server's web site. MeshCentral looks for this folder only when it starts
# MeshCentral's own agent needs our rule beside it, which the server can't put there by itself
RULE_HINT = ("The agent can end when a screen is opened and closed quickly, and the computer then stays away. To have it start again by itself, run this once in the "
             "computer's Terminal tab, as root")
# What the person has to know about it, here and in virtual-virtman
TRIAL = ("It is a test version of MeshCentral's agent. All Linux computers of this server get it, and an agent runs with full rights. If one of them makes trouble, "
         "go back to the older agent here.")


class Stop(Exception):
    """It cannot go on. The text says why, and what to do."""


def say(text):
    """One line for the person, at once: the window of virtual-virtman shows them as they come."""
    print(text, flush=True)


def run(*args, stdin=None, check=True, quiet=False, **kw):
    """Run a command and return its output. When it fails, stop with what it said, unless check is off."""
    r = subprocess.run(args, input=stdin, stdin=None if stdin is not None else subprocess.DEVNULL, capture_output=True, text=True, errors="replace",
                       env={**os.environ, "LC_ALL": "C.UTF-8", "DEBIAN_FRONTEND": "noninteractive"}, **kw)
    if check and r.returncode:
        said = "" if quiet else (r.stderr.strip() or r.stdout.strip())[-1500:]
        raise Stop(f"{os.path.basename(args[0])} failed" + (f":\n{said}" if said else "."))
    return r


def read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def write(path, text, mode=0o644, owner=None):
    """Write a file in one piece, so that nobody ever sees half of it. Returns whether anything changed."""
    if read(path) == text and os.path.exists(path):
        return False
    new = f"{path}.new"
    with contextlib.suppress(FileNotFoundError):
        os.unlink(new)
    with os.fdopen(os.open(new, os.O_CREAT | os.O_EXCL | os.O_WRONLY, mode), "w", encoding="utf-8") as f:
        f.write(text)
        os.fchmod(f.fileno(), mode)
        if owner:
            who = pwd.getpwnam(owner)
            os.fchown(f.fileno(), who.pw_uid, who.pw_gid)
    os.replace(new, path)
    return True


def ours(path):
    return MARK in read(path)


# ------------------------------------------------ what nginx has now

def blocks(text, name):
    """The contents of every "name { … }" in an nginx configuration. Comments are out already, see plain()."""
    out = []
    for m in re.finditer(rf"(?<![\w-]){name}\s*\{{", text):
        depth, i = 1, m.end()
        while i < len(text) and depth:
            depth += {"{": 1, "}": -1}.get(text[i], 0)
            i += 1
        out.append(text[m.end():i - 1])
    return out


def plain(text):
    """The configuration without comments. A # inside a word, such as a colour in a rewrite, is none."""
    return re.sub(r"(?m)(^|\s)#.*$", r"\1", text)


def listens(text, port):
    """The addresses on which nginx's sites take this port, as "" for all of them, "192.168.1.5:" or "[::]:". And whether one of them expects another
    proxy in front (proxy_protocol).

    A new site has to listen on the same ones. nginx gives a connection to the sites with the most exact address, so beside a site on 192.168.1.5:443
    one on 443 would never be asked."""
    found, wrapped = [], False
    for server in blocks(plain(text), "server"):
        for m in re.finditer(r"(?<![\w-])listen\s+([^;]+);", server):
            where, *words = m[1].split()
            if where.startswith("unix:"):
                continue
            head, _, tail = where.rpartition(":") if not where.endswith("]") else (where, "", "80")
            if not tail.isdigit():              # an address alone means port 80
                head, tail = where, "80"
            if int(tail) != port:
                continue
            wrapped = wrapped or "proxy_protocol" in words
            head = "" if head in ("", "*", "0.0.0.0") else head + ":"
            if head not in found:
                found.append(head)
    # Nothing there yet: everywhere, and with IPv6 only where this computer has it. nginx refuses an address of a kind that is turned off.
    return found or ["", *(["[::]:"] if os.path.exists("/proc/net/if_inet6") else [])], wrapped


def names_of(text):
    """Every name that nginx's sites answer to."""
    return {n for s in blocks(plain(text), "server") for m in re.finditer(r"(?<![\w-])server_name\s+([^;]+);", s) for n in m[1].split()}


def certificates_in(text):
    """[(certificate, key)] that the sites use, in the order that they come."""
    out = []
    for s in blocks(plain(text), "server"):
        crt, key = (re.search(rf"(?<![\w-]){k}\s+([^;]+);", s) for k in ("ssl_certificate", "ssl_certificate_key"))
        if crt and key and (pair := (crt[1].strip().strip("\"'"), key[1].strip().strip("\"'"))) not in out:
            out.append(pair)
    return out


def covers(pattern, name):
    """Whether a name in a certificate is this one, or a star that includes it. A star stands for one part only."""
    pattern = pattern.lower()
    return pattern == name or pattern.startswith("*.") and pattern[2:] == name.partition(".")[2]


def fits(crt, name):
    """Whether this certificate file is for the name and still good for a week."""
    r = run("openssl", "x509", "-in", crt, "-noout", "-checkend", str(7 * 86400), "-ext", "subjectAltName", check=False)
    return not r.returncode and any(covers(n, name) for n in re.findall(r"DNS:([^,\s]+)", r.stdout))


# ------------------------------------------------ the files that it writes

def site(name, port, crt="", key="", http=("",), https=("",), proof=PROOF):
    """The nginx site. Without a certificate it only has port 80, which is enough to get one.

    proof: the folder for Let's Encrypt. One that certbot has noted for this name already stays, or it could not renew the certificate.

    The times: MeshCentral sends something through every open connection each 300 seconds (agentPong and browserPong), and nginx waits 330. With its
    usual 60 seconds it would cut every quiet agent and every idle screen."""
    def on(places, port, *words):
        return "\n".join(f"    listen {' '.join([f'{p}{port}', *words])};" for p in places)
    text = f"""{MARK} Changes here are lost when it runs again.
# MeshCentral itself listens on 127.0.0.1:{port} only. Settings: {DATA}/config.json

# A WebSocket needs these words passed on. Everything else must not have them.
map $http_upgrade $meshcentral_connection {{
    default upgrade;
    ''      close;
}}

server {{
{on(http, 80)}
    server_name {name};

    # Let's Encrypt looks here before it gives or renews the certificate.
    location ^~ /.well-known/acme-challenge/ {{
        root {proof};
        default_type text/plain;
    }}
    location / {{
        return 301 https://$host$request_uri;
    }}
}}
"""
    if not crt:
        return text
    return text + f"""
server {{
{on(https, 443, 'ssl')}
    server_name {name};

    ssl_certificate {crt};
    ssl_certificate_key {key};
    ssl_session_cache shared:meshcentral:10m;

    # MeshCentral sends something each 300 seconds, so a connection that is silent for longer is dead.
    proxy_send_timeout 330s;
    proxy_read_timeout 330s;

    # Files that are sent to a computer can be large, and go through without being stored here first.
    client_max_body_size 0;
    proxy_request_buffering off;
    proxy_buffering off;

    location / {{
        proxy_pass http://127.0.0.1:{port}/;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection $meshcentral_connection;
        proxy_set_header Host $host;
        # Who is really calling. MeshCentral believes this from 127.0.0.1 only. Without it, one stranger who guesses passwords would shut out everyone.
        proxy_set_header X-Forwarded-Host $host:$server_port;
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_set_header X-Forwarded-Proto $scheme;
    }}
}}
"""


def settings(name, port, old=None, two_step=None, wayland=None, updates=None):
    """MeshCentral's config.json. old: the one that is there. What the person added to it stays, and so do their choices about accounts.
    two_step: whether every account must have a second step, None to leave it as it is, and on at the first time.
    wayland: "project" for the newer agent, "off" for the older one. None leaves it as it is, and is project
    when nobody decided yet.
    updates: who may update the server, see set_updates(). None leaves it as it is, and only a person can at the first time."""
    out = json.loads(json.dumps(old)) if old else {}
    s, d = out.setdefault("settings", {}), out.setdefault("domains", {}).setdefault("", {})
    s.update({
        "cert": name, "WANonly": True,          # agents call this name, and nothing searches the home network
        "port": port, "portBind": "127.0.0.1", "aliasPort": 443, "exactPorts": True,
        "redirPort": 0, "mpsPort": 0,           # port 80 is nginx's, and Intel AMT is not used
        "tlsOffload": "127.0.0.1",              # nginx does the encryption
        "agentPong": 300, "browserPong": 300})
    s.setdefault("sessionKey", secrets.token_hex(32))
    s.setdefault("selfUpdate", False)
    d.setdefault("title", "MeshCentral")
    d.setdefault("newAccounts", False)
    # The agents compare the certificate that they see with the one that MeshCentral knows, so it asks nginx for it. Over 127.0.0.1, because many
    # routers do not let a computer reach its own outside address.
    d["certUrl"] = "https://127.0.0.1:443/"
    rules = d.setdefault("passwordRequirements", {})
    rules.setdefault("min", 10)
    rules.setdefault("force2factor", True)
    if two_step is not None:
        rules["force2factor"] = two_step
    if updates is not None:
        set_updates(s, d, updates)
    # An empty name means that the person said no, which is not the same as nobody having been asked. A list of their own stays, unless they decide here.
    agents = s.setdefault("agentDownloads", {})
    agents.setdefault("manifest", PROJECT)
    if wayland is not None:
        agents["manifest"] = {"project": PROJECT, "off": ""}[wayland]
    return out


def set_updates(s, d, updates):
    """Who may update the server, in its settings s and its site's d. "off": nobody, "button": a person, on the server's page, "auto": also the server itself,
    at night. MeshCentral takes the names in any case, so an older spelling of the person's own is looked for."""
    for key in [k for k in s if k.lower() == "selfupdate"]:
        del s[key]
    s["selfUpdate"] = updates == "auto"
    key = next((k for k in d if k.lower() == "myserver"), "myServer")
    now = d.get(key, True)
    if now is False:                            # the person hid the whole page, so there is no button either
        return
    now = now if isinstance(now, dict) else {}
    # As soon as one of these is written down, MeshCentral takes each one that is missing as "no", so all of them have to be there
    full = {k: next((v for o, v in now.items() if o.lower() == k.lower()), not now) for k in ("Backup", "Restore", "Upgrade", "ErrorLog", "Console", "Trace", "Config")}
    full["Upgrade"] = updates != "off"
    if all(full.values()):
        d.pop(key, None)
    else:
        d[key] = full


def drop_agent():
    """Takes the agent that we had changed out of the server's folder for agents, because the person chose another one. Returns whether there was one. A file that the person
    put there stays: the note beside it has the fingerprint of the one that came from here."""
    path, note = f"{DATA}/agents/meshagent_x86-64", f"{DATA}/agents/.virtmenu"
    try:
        with open(path, "rb") as f:
            there = hashlib.sha384(f.read()).hexdigest()
    except FileNotFoundError:
        return False
    if there != read(note).strip():
        say(f"There is an agent of your own in {path}. It stays, and Linux computers get that one.")
        return False
    os.unlink(path)
    os.unlink(note)
    return True


def old_agents():
    """Whether the installed MeshCentral still hands out the agent without Wayland by itself. A later version may bring a newer one than ours, and then our
    list must not hold it back."""
    try:
        releases = json.loads(read(f"{HOME}/node_modules/meshcentral/agents/agent-defaults.json"))["releases"]
        return any(r["tag"] == OLD_AGENT and any(f["filename"] == "meshagent_x86-64" for f in r["files"]) for r in releases)
    except (ValueError, KeyError, TypeError):
        return False


SERVICE = f"""{MARK}
[Unit]
Description=MeshCentral server
After=network-online.target nginx.service mysql.service mariadb.service
Wants=network-online.target

[Service]
User={USER}
Group={USER}
WorkingDirectory={HOME}
Environment=NODE_ENV=production
ExecStart=/usr/bin/node {HOME}/node_modules/meshcentral
Restart=always
RestartSec=10
# It faces the internet, so it gets no more of this computer than it needs: its own folder.
NoNewPrivileges=yes
ProtectSystem=strict
ReadWritePaths={HOME}
ProtectHome=yes
PrivateTmp=yes
UMask=0077
PrivateDevices=yes
ProtectKernelModules=yes
ProtectKernelTunables=yes
ProtectControlGroups=yes
RestrictSUIDSGID=yes

[Install]
WantedBy=multi-user.target
"""


# ------------------------------------------------ the steps

def look(name):
    """What is here. Stops when something makes the setup impossible, before anything is changed."""
    if not NAME.fullmatch(name):
        raise Stop(f"“{name}” is not a name for a server. Example: mesh.example.com")
    if not shutil.which("apt-get"):             # the folders of nginx, the packages and the database are all laid out in Ubuntu's way here
        raise Stop("This setup puts a MeshCentral server on Ubuntu and its relatives only. A server that runs elsewhere works with virtual-virtman on any system: connect to it. Nothing was changed.")
    if not shutil.which("nginx") or not os.path.isdir("/etc/nginx"):
        raise Stop("nginx is not installed on this computer as an Ubuntu package. If yours runs in a container, such as Nginx Proxy Manager, this setup can't add a site to it. "
                   "Nothing was changed.")
    if run("systemctl", "is-active", "nginx", check=False).returncode:
        raise Stop("nginx is installed here, but it isn't running, so your web server is another program or runs somewhere else. Nothing was changed.")
    if not os.path.isdir("/etc/nginx/sites-enabled"):
        raise Stop("nginx has no folder /etc/nginx/sites-enabled here, so it isn't set up in Ubuntu's way. Nothing was changed.")
    now = run("nginx", "-T", check=False)
    if now.returncode:
        raise Stop(f"nginx is not content with the sites that it has now. This has to be put right first:\n{now.stderr.strip()[-800:]}")
    parts = dict(re.findall(r"(?ms)^# configuration file (\S+?):\n(.*?)(?=^# configuration file |\Z)", now.stdout))
    if ours(SITE):                              # our own file is none of the others when this runs again
        parts.pop(SITE, None)
        parts.pop(LINK, None)
    taken = [path for path, text in parts.items() if name in names_of(text)]
    for path in taken:
        if len(taken) > 1 or names_of(parts[path]) != {name} or "default_server" in plain(parts[path]) or os.path.dirname(path) not in ("/etc/nginx/sites-enabled", "/etc/nginx/conf.d"):
            raise Stop(f"nginx has a site for {name} already, in {' and '.join(taken)}. It stands there together with something else, so this setup leaves it alone. Take the server blocks "
                       f"for {name} out of there, check with  sudo nginx -t  and run this again. Nothing was changed.")
    if not ours(SITE) and any(os.path.lexists(p) and (not taken or os.path.realpath(p) != os.path.realpath(taken[0])) for p in (SITE, LINK)):
        raise Stop(f"There is a site named meshcentral in nginx already, for another name, and this setup didn't make it: {SITE}. Nothing was changed.")
    others = "".join(text for path, text in parts.items() if path not in taken)
    http, wrapped1 = listens(others, 80)
    https, wrapped2 = listens(others, 443)
    if wrapped1 or wrapped2:
        raise Stop("Your nginx gets its visitors through another proxy (proxy_protocol). This setup doesn't handle that. Nothing was changed.")
    if os.path.lexists(HOME) and not ours(f"{HOME}/.virtmenu") and (os.path.islink(HOME) or not os.path.isdir(HOME) or os.listdir(HOME)):
        raise Stop(f"There is something in {HOME} already that this setup didn't put there" + (", and it looks like a MeshCentral. If that one works, you don't need this setup: connect virtual-virtman "
                   "to it. To start anew" if os.path.isdir(f"{HOME}/meshcentral-data") or os.path.isdir(f"{HOME}/node_modules") else ". To go on") +
                   f", move it out of the way:  sudo mv {HOME} {HOME}.old  and run this again. Nothing was changed.")
    if os.path.lexists(UNIT) and not ours(UNIT):
        raise Stop(f"This computer has a service named meshcentral already, and this setup didn't make it: {UNIT}. If that MeshCentral works, connect virtual-virtman to it. Otherwise take it away "
                   f"first:  sudo systemctl disable --now meshcentral  and  sudo rm {UNIT}  Nothing was changed.")
    try:
        found = sorted({a[4][0] for a in socket.getaddrinfo(name, 443, proto=socket.IPPROTO_TCP)})
    except OSError:
        found = []
    # One that certbot has for this very name first, then one of any site here, such as a star for the whole domain
    pair = next((p for p in [*certbot_has(name), *certificates_in("".join(parts.values()))] if fits(p[0], name)), None)
    return {"http": http, "https": https, "found": found, "pair": pair, "taken": taken[0] if taken else ""}


def certbot_has(name):
    """[(certificate, key)] of everything that certbot keeps here, the one that is called like the name first."""
    live = f"{CERTBOT}/live"
    each = sorted(os.listdir(live) if os.path.isdir(live) else [], key=lambda d: (d != name, d))
    return [(f"{live}/{d}/fullchain.pem", f"{live}/{d}/privkey.pem") for d in each if os.path.isdir(f"{live}/{d}")]


def renewal(crt):
    """certbot's own notes on how it renews a certificate, as {word: value}. Empty for one that is not certbot's. They are only read, never changed."""
    m = re.fullmatch(rf"{CERTBOT}/live/([^/]+)/fullchain\.pem", crt)
    return dict(re.findall(r"(?m)^\s*([\w.-]+)\s*=\s*(.*?)\s*$", read(f"{CERTBOT}/renewal/{m[1]}.conf"))) if m else {}


def proof_for(crt, name):
    """The folder in which Let's Encrypt has to find its proof when this certificate is renewed."""
    r = renewal(crt)
    return (r.get(name) or r.get("webroot_path", "").strip(",").split(",")[0]).strip() or PROOF if r.get("authenticator") == "webroot" else PROOF


def free_port():
    """The port for MeshCentral: the one that it has, else 4430 as in its guide, or the next one that nobody uses."""
    for home in (HOME, OLD):                    # the old one: its settings are about to move here
        with contextlib.suppress(ValueError, KeyError, TypeError):
            return int(json.loads(read(f"{home}/meshcentral-data/config.json"))["settings"]["port"])
    for port in range(4430, 4530):
        with contextlib.suppress(OSError), socket.socket() as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind(("127.0.0.1", port))
            return port
    raise Stop("No port between 4430 and 4530 is free.")


def node_version():
    r = run("node", "--version", check=False) if shutil.which("node") else None
    m = re.match(r"v(\d+)\.(\d+)\.(\d+)", r.stdout) if r else None
    return tuple(map(int, m.groups())) if m else None


def programs():
    """Node.js and npm from Ubuntu, unless good ones are here."""
    if (node_version() or (0,)) < NODE or not shutil.which("npm"):
        have = node_version()
        if have and have < NODE and run("dpkg", "-S", os.path.realpath(shutil.which("node")), check=False).returncode:
            raise Stop(f"The Node.js here is version {'.'.join(map(str, have))}, which didn't come from Ubuntu. MeshCentral needs {'.'.join(map(str, NODE))}. Update it first.")
        say("Installing Node.js from Ubuntu…")
        run("apt-get", "update", "-q", check=False)
        run("apt-get", "install", "-y", "-q", "--no-install-recommends", "nodejs", "npm")
    if (node_version() or (0,)) < NODE:
        raise Stop(f"Ubuntu's Node.js here is older than {'.'.join(map(str, NODE))}, which MeshCentral needs. Ubuntu 26.04 has a newer one.")


def as_user(*args, stdin=None, check=True, quiet=False):
    """Run something as the server's own user, in its folder."""
    return run("runuser", "-u", USER, "--", "env", f"HOME={HOME}", *args, stdin=stdin, check=check, quiet=quiet, cwd=HOME)


def move():
    """Bring an install from the old place here. The old one stays until the server has answered from the new one, see install(). It is copied and not
    moved, because /var can be another disk, and because a copy that fails halfway then harms nothing."""
    if not ours(f"{OLD}/.virtmenu") or ours(f"{HOME}/.virtmenu"):
        return
    say(f"Moving MeshCentral from {OLD} to {HOME}…")
    ran = run("systemctl", "is-active", "meshcentral", check=False).returncode == 0
    run("systemctl", "stop", "meshcentral", check=False)       # it would go on writing into the old place
    new = f"{HOME}.new"
    try:
        shutil.rmtree(new, ignore_errors=True)
        os.makedirs(new, mode=0o700)            # closed from the first moment, also while the keys are being copied
        run("cp", "-a", "--", f"{OLD}/.", new)
        os.chmod(new, 0o700)                    # cp has given it the rights of the old one
        config = f"{new}/meshcentral-data/config.json"
        if OLD in (text := read(config)):       # paths that the person wrote there
            write(config, text.replace(f"{OLD}/", f"{HOME}/"), 0o600, USER)
        write(f"{new}/{os.path.basename(MOVED)}", MARK + "\n")
        if os.path.isdir(HOME):
            os.rmdir(HOME)                      # empty, look() has made sure
        os.rename(new, HOME)
    except (Stop, OSError) as e:
        shutil.rmtree(new, ignore_errors=True)
        if ran:
            run("systemctl", "start", "meshcentral", check=False)
        raise Stop(f"Moving did not work, so MeshCentral stays in {OLD} as it was. {e}") from e
    run("usermod", "--home", HOME, USER, check=False)


def moved():
    """The server runs from the new place, so the old copy goes. It has keys and accounts in it, too."""
    if os.path.exists(MOVED):
        if ours(f"{OLD}/.virtmenu"):
            shutil.rmtree(OLD)
        os.unlink(MOVED)
        say(f"{OLD} is gone. Everything is in {HOME} now.")


def hand_out(chosen):
    """Which agent Linux computers get. chosen: the manifest in the server's settings. Returns whether anything changed."""
    changed = False
    if chosen in (WAYLAND, PROJECT):
        newer = not old_agents()
        if chosen == WAYLAND and os.path.exists(f"{DATA}/agents/meshagent_x86-64"):
            say("Linux computers go on getting the agent that this server has now. To hand out MeshCentral's own, run this with --wayland project.")
        elif not newer:
            say("Linux computers get the newer agent, which can show Wayland desktops, as the MeshCentral project made it.")
        else:
            say("This MeshCentral brings newer agents itself, so it hands out its own.")
        # The list goes before the server's own one. With a newer server it would hold back the other kinds of computers, so it stays empty then
        changed = write(f"{DATA}/{chosen}", json.dumps({"schemaVersion": 1, "releases": []} if newer else WAYLAND_AGENTS, indent=2) + "\n", 0o600, USER)
    if chosen != WAYLAND:                       # a server that was set up with our agent keeps it, until the person chooses
        changed |= drop_agent()
    return changed


def server(name, port, two_step=None, wayland=None, updates=None):
    """The program itself, its user, its settings and its service."""
    try:
        pwd.getpwnam(USER)
    except KeyError:
        run("useradd", "--system", "--user-group", "--home-dir", HOME, "--shell", "/usr/sbin/nologin", USER)
    os.makedirs(HOME, mode=0o700, exist_ok=True)
    os.makedirs(DATA, mode=0o700, exist_ok=True)
    who = pwd.getpwnam(USER)
    for d in (HOME, DATA):
        os.chown(d, who.pw_uid, who.pw_gid)
        os.chmod(d, 0o700)                      # the keys, the accounts and the backups are in there, and other web sites next door
    write(f"{HOME}/.virtmenu", MARK + "\n")     # says that the folder is ours, also when this stops halfway
    try:
        have = json.loads(read(f"{HOME}/node_modules/meshcentral/package.json"))["version"]
    except (ValueError, KeyError):
        have = None
    # A newer one stays: the person updated it, and its data may not fit an older one any more.
    if have is None or tuple(map(int, re.findall(r"\d+", have)[:3])) < tuple(map(int, VERSION.split("."))):
        say(f"Fetching MeshCentral {VERSION}…")
        run("systemctl", "stop", "meshcentral", check=False)
        as_user("npm", "install", "--no-audit", "--no-fund", "--loglevel=error", f"meshcentral@{VERSION}")
    old = read(f"{DATA}/config.json")
    try:
        new = settings(name, port, json.loads(old) if old else None, two_step, wayland, updates)
    except ValueError as e:
        raise Stop(f"{DATA}/config.json has a mistake in it: {e}") from e
    changed = hand_out(new["settings"]["agentDownloads"]["manifest"])
    if check := (base64.b64decode(CHECK).decode() if CHECK else read(CHECK_FILE)):
        new_folder = not os.path.isdir(PUBLIC)
        for d in (os.path.dirname(PUBLIC), PUBLIC):
            os.makedirs(d, mode=0o755, exist_ok=True)
        # The program's own text goes in front of it: from a pipe it can't read itself, and it needs that to go on after the agent's restart
        write(f"{PUBLIC}/c", f"SOURCE = {check!r}\nexec(compile(SOURCE, 'mesh-screen-check', 'exec'))\n", 0o644, USER)
        changed |= new_folder                   # a change of the file alone needs no restart
    changed |= write(f"{DATA}/config.json", json.dumps(new, indent=2) + "\n", 0o600, USER)
    if write(UNIT, SERVICE):
        run("systemctl", "daemon-reload")
        changed = True
    return changed


# ------------------------------------------------ its database

def database_in(config):
    """Which database these settings name, and how to reach it: ("mysql", {...}), or ("", {}) for the built-in one. MeshCentral takes the names in any
    case, and the way there as a block or as one line."""
    found = {k.lower(): v for k, v in config.get("settings", {}).items() if v}
    kind = next((k for k in KINDS if k in found), "")
    way = found.get(kind, {})
    if kind in SQL and isinstance(way, str):    # taken apart just as MeshCentral does it
        way = dict(zip(("user", "password", "host", "port", "database"), re.split(r"[:@/]+", way)[1:]))
    return kind, {k.lower(): v for k, v in way.items()} if isinstance(way, dict) else {}


def with_database(config, kind="", way=None):
    """The settings with another database in them. Without a kind it is the built-in one."""
    out = json.loads(json.dumps(config))
    s = out.setdefault("settings", {})
    for key in [k for k in s if k.lower() in KINDS]:
        del s[key]
    if kind:
        s[SQL[kind]] = way
    return out


def config_now():
    """The server's settings as they are in the file."""
    try:
        return json.loads(read(f"{DATA}/config.json") or "{}")
    except ValueError as e:
        raise Stop(f"{DATA}/config.json has a mistake in it: {e}") from e


def mesh_command(*args):
    """Ask MeshCentral itself to do something with its database, whichever that is. It ends with 0 also when it failed, so look at what it says."""
    r = as_user("node", f"{HOME}/node_modules/meshcentral", *args, check=False)
    return f"{r.stdout}\n{r.stderr}".strip()


def accounts():
    """The accounts on the server. The built-in database is a file that must not be opened twice, so the server only stops when a look at it is not enough."""
    if not database_in(config_now())[0]:
        found = re.findall(r'"_id":"(user/[^"]+)"', read(f"{DATA}/meshcentral.db"))
        if found:
            return sorted(set(found))
        run("systemctl", "stop", "meshcentral", check=False)
    said = mesh_command("--listuserids")
    found = sorted({x.strip() for x in said.splitlines() if x.startswith("user/")})
    if not found and re.search(r"unable to connect|database failed|connection error|SQLERR", said, re.I):
        raise Stop(f"MeshCentral does not reach its database, so nothing was changed there:\n{said[-600:]}")
    return found


def account(user, password):
    """The first account, which may do everything on the server. Only while there is none, and before the server runs, because it keeps the accounts
    in memory. The password goes to Node over a pipe, and only its hash is on a command line, where other programs could see it."""
    if accounts():
        say("There is an account already, so no new one was made.")
        return
    if not user:
        raise Stop("This server has no account yet. Run this again with a name and a password for yours.")
    mc = f"{HOME}/node_modules/meshcentral"
    code = f"let p='';process.stdin.on('data',d=>p+=d).on('end',()=>require('{mc}/pass').hash(p,(e,s,h)=>{{if(e)process.exit(1);process.stdout.write(s+','+h)}}))"
    hashed = as_user("node", "-e", code, stdin=password, quiet=True).stdout.strip()
    run("systemctl", "stop", "meshcentral", check=False)
    mesh_command("--createaccount", user, "--hashpass", hashed)
    mesh_command("--adminaccount", user)
    if not accounts():
        raise Stop("MeshCentral did not make the account.")
    say(f"Made the account {user}.")


# Looks into a database without changing anything. The sign-in comes over standard input. "ours" says whether the table "main" is MeshCentral's, because
# other programs may have one of that name.
LOOK = """let t='';process.stdin.on('data',d=>t+=d).on('end',async()=>{
const w=JSON.parse(t),name=w.database;delete w.database;const out={};
try{const c=await require('mysql2/promise').createConnection({...w,connectTimeout:10000});
const q=async(s,a)=>(await c.query(s,a))[0];
out.version=(await q('SELECT VERSION() AS v'))[0].v;
out.there=(await q('SELECT 1 FROM information_schema.schemata WHERE schema_name=?',[name])).length>0;
out.tables=(await q('SELECT table_name AS n FROM information_schema.tables WHERE table_schema=?',[name])).map(r=>r.n);
const cols=(await q("SELECT column_name AS n FROM information_schema.columns WHERE table_schema=? AND table_name='main'",[name])).map(r=>r.n);
out.ours=['id','type','domain','extra','extraex','doc'].every(x=>cols.includes(x));
out.count={};
if(out.ours){for(const r of await q('SELECT type AS t, COUNT(*) AS n FROM `'+name+'`.main GROUP BY type'))out.count[r.t]=Number(r.n);
for(const x of ['events','power'])if(out.tables.includes(x))out[x]=Number((await q('SELECT COUNT(*) AS n FROM `'+name+'`.'+x))[0].n);}
await c.end();}catch(e){out.error=e.message||e.code||String(e)}
process.stdout.write(JSON.stringify(out),()=>process.exit())})"""


def look_into(way):
    """What is in a database: see LOOK."""
    r = as_user("node", "-e", LOOK, stdin=json.dumps(way), quiet=True)
    try:
        out = json.loads(r.stdout)
    except ValueError as e:
        raise Stop("The database could not be looked at.") from e
    if out.get("error"):
        raise Stop(f"No way into the database at {way['host']}: {out['error']}\nThe server's own database was not changed.")
    return out


def in_words(count):
    """How many accounts and computers, for the person."""
    return " and ".join(f"{n} {word}{'' if n == 1 else 's'}" for n, word in ((count.get("user", 0), "account"), (count.get("node", 0), "computer")))


def driver(name):
    """The part that MeshCentral needs to talk to this kind of database, in the version that it asks for. Without this it would fetch it at its next start."""
    if os.path.isdir(f"{HOME}/node_modules/{name}"):
        return
    wanted = re.search(rf"'({name}@[\d.]+)'", read(f"{HOME}/node_modules/meshcentral/meshcentral.js"))
    say(f"Fetching the part of MeshCentral for this database ({name})…")
    as_user("npm", "install", "--no-audit", "--no-fund", "--loglevel=error", wanted[1] if wanted else name)


def dump_tool(kind, config):
    """MeshCentral's own backups of such a database need the program mysqldump. Newer MariaDB packages may only have it under its new name."""
    if shutil.which("mysqldump"):
        return config
    if not shutil.which("mariadb-dump"):
        say("Installing the program that MeshCentral makes its backups with…")
        run("apt-get", "install", "-y", "-q", "--no-install-recommends", "mysql-client" if kind == "mysql" else "mariadb-client")
    if not shutil.which("mysqldump") and shutil.which("mariadb-dump"):
        key = next((k for k in config["settings"] if k.lower() == "autobackup"), "autoBackup")
        if isinstance(config["settings"].setdefault(key, {}), dict):        # false there means that the person wants no backups
            config["settings"][key].setdefault("mysqlDumpPath", shutil.which("mariadb-dump"))
    return config


def new_database(name):
    """A database of its own in the MySQL or MariaDB of this computer, with a user who may do nothing else there, and a password that nobody has to know.
    Root gets in without a password on Ubuntu. What exists is left alone. Its sign-in is kept, so that a second try finds it again."""
    with contextlib.suppress(ValueError):
        kept = json.loads(read(NEW_DB))
        if kept.get("database") == name:
            return kept
    if not any(shutil.which(x, path="/usr/sbin:/usr/bin:/usr/local/sbin:/usr/libexec") for x in ("mysqld", "mariadbd")):
        say("Installing MySQL from Ubuntu…")
        run("apt-get", "install", "-y", "-q", "mysql-server")
    client = shutil.which("mysql") or shutil.which("mariadb")
    if not client:
        raise Stop("The program mysql is missing here. Put it in with:  sudo apt install mysql-client")

    def sql(text):
        """Over standard input, so that the password is on no command line."""
        r = run(client, "--protocol=socket", "-N", "-B", stdin=text, check=False)
        if r.returncode:
            raise Stop(f"The database server here does not let root in, or refused:\n{r.stderr.strip()[-500:]}\nYou can make the database and its user yourself, "
                       "and choose the database that exists.")
        return r.stdout.strip()
    if sql(f"SELECT COUNT(*) FROM information_schema.schemata WHERE schema_name='{name}';") != "0":
        raise Stop(f"There is a database {name} here already, perhaps from an earlier MeshCentral. To use it, choose the database that exists, with its user and password. "
                   "Or give the new one another name. Nothing was changed.")
    if sql(f"SELECT COUNT(*) FROM mysql.user WHERE user='{name[:32]}';") != "0":
        raise Stop(f"There is a user {name[:32]} in the database server already. Give the new database another name. Nothing was changed.")
    port = sql("SELECT @@port;")
    way = {"host": "127.0.0.1", "port": int(port), "user": name[:32], "password": secrets.token_urlsafe(24), "database": name}
    write(NEW_DB, json.dumps(way) + "\n", 0o600, USER)
    # Both names of this computer, because a server that looks up no names only knows the number. An underscore would stand for any letter in a GRANT.
    people = [f"'{way['user']}'@'{h}'" for h in ("localhost", "127.0.0.1")]
    try:
        sql(f"CREATE DATABASE `{name}` CHARACTER SET utf8mb4;" + "".join(
            f"CREATE USER {who} IDENTIFIED BY '{way['password']}'; GRANT ALL PRIVILEGES ON `{name.replace('_', chr(92) + '_')}`.* TO {who};" for who in people))
    except Stop:
        os.unlink(NEW_DB)                       # a sign-in that leads nowhere must not be found the next time
        raise
    say(f"Made the database {name} here, with a user of its own.")
    return way


def database(choice, given=None, take=False):
    """Put the server onto the database that the person chose. Returns whether anything changed.

    choice: "" leaves it as it is, "existing" is one that they give the sign-in for, "new" makes one here, "builtin" goes back to the file.
    take: go on with the accounts and computers that the database has, and leave the server's present ones behind. Nothing is mixed or written over, because
    two servers in one database would damage both."""
    config = config_now()
    kind, now = database_in(config)
    if choice in ("", None) or (choice == "builtin" and not kind):
        return False
    if choice == "builtin":
        say(f"Going back to the built-in database. {BACK}")
        return switch(with_database(config))
    given = {k: v for k, v in (given or {}).items() if v not in ("", None)}
    name = str(given.get("database", "meshcentral"))
    if not DB_NAME.fullmatch(name):
        raise Stop("The name of the database can only have letters, numbers and underscores. MeshCentral doesn't take others.")
    if choice == "new" and kind in SQL and now.get("host") in ("127.0.0.1", "localhost") and now.get("database", "meshcentral") == name:
        say(f"The server is on {SHOWN[kind]} already.")     # the second time with the same answers
        return False
    driver("mysql2")                            # also for looking into MariaDB, which speaks the same language
    if choice == "new":
        way = new_database(name)
    else:
        if not given.get("user"):
            raise Stop("The name of the database's user is missing.")
        try:
            port = int(given.get("port", 3306))
        except ValueError as e:
            raise Stop("The port has to be a number.") from e
        way = {"host": given.get("host", "127.0.0.1"), "port": port, "user": given["user"], "password": given.get("password", ""), "database": name}
    there = look_into(way)
    target = "mariadb" if "mariadb" in there["version"].lower() else "mysql"
    if there["tables"] and not there["ours"]:
        raise Stop(f"The database {name} belongs to another program. MeshCentral needs one for itself. Nothing was changed.")
    say(f"Reached {SHOWN[target]} {there['version'].split('-')[0]} at {way['host']}." + (f" It has a MeshCentral with {in_words(there['count'])}." if there["count"].get("user") else ""))
    if "'" in way["password"]:
        say("Note: MeshCentral can't make its own backups with a ' in the database password. Everything else works.")
    if way["host"] not in ("127.0.0.1", "localhost", "::1"):
        say("Note: the way to that computer is not encrypted. To change that, add \"ssl\" to the database in config.json, as MeshCentral's guide shows.")
    driver("mysql2" if target == "mysql" else "mariadb")
    same = kind in SQL and (str(now.get("host")), str(now.get("port", 3306)), now.get("database", "meshcentral")) == (way["host"], str(way["port"]), name)
    if same:                                    # only another user or password, so what else the person wrote there stays
        new = with_database(config, target, {**now, **way})
        return new != config and switch(new)
    new = dump_tool(target, with_database(config, target, way))
    filled = any(there["count"].get(x) for x in ("user", "node", "mesh"))
    mine = accounts()
    if filled and mine and not take:
        raise Stop(f"Both have accounts: this server, and the database with {in_words(there['count'])}. They can't be joined. To go on with the ones in the database and leave this server's "
                   "behind, tick “Use what is in the database” in virtual-virtman, or add --take to the command. Nothing was changed.")
    if filled:
        say(f"Using what is in the database. {KEYS}")
        return switch(new)
    if mine and kind:
        raise Stop(f"This server is on {SHOWN[kind]} now, and only the built-in database can be moved from here. Copy it with the tools of {SHOWN[kind]} first, and then choose the copy as the "
                   "database that exists. Nothing was changed.")
    return switch(new, way if mine else None)


def switch(new, move_to=None):
    """Give the server these settings while it stands still, with a copy of its data put aside first. move_to: the empty database that everything goes into.
    If anything goes wrong, the server runs on as before, with the old settings. The built-in database is only read, so it is complete then."""
    was_running = run("systemctl", "is-active", "meshcentral", check=False).returncode == 0
    old = read(f"{DATA}/config.json")
    try:
        run("systemctl", "stop", "meshcentral", check=False)
        aside = f"{HOME}/before-database-change-{time.strftime('%Y%m%d-%H%M%S')}"
        run("cp", "-a", DATA, aside)            # the folder is closed to others, and so is its copy
        say(f"A copy of the server's data is in {aside}.")
        write(f"{DATA}/config.json", json.dumps(new, indent=2) + "\n", 0o600, USER)
        if move_to:
            say("Moving the accounts and computers…")
            moved_all(mesh_command("--nedbtodb"), move_to)
        elif database_in(new)[0]:
            accounts()                          # stops here if MeshCentral itself doesn't get in
    except BaseException:
        write(f"{DATA}/config.json", old, 0o600, USER)
        if was_running:
            run("systemctl", "start", "meshcentral", check=False)
        raise
    with contextlib.suppress(FileNotFoundError):
        os.unlink(NEW_DB)                       # config.json has it now
    return True


def moved_all(said, way):
    """Whether everything came over. MeshCentral says "Done" also when the database refused something, so this counts in both places."""
    done = re.search(r"Done\. (\d+) record\D+(\d+) event\D+(\d+) power", said)
    sent = {}
    for line in read(f"{DATA}/meshcentral.db").splitlines():
        with contextlib.suppress(ValueError):   # the last line for each thing counts, and it may say that the thing is gone. A database with a key of its own can't be read here
            x = json.loads(line)
            if "_id" in x:
                sent[x["_id"]] = None if x.get("$$deleted") else x.get("type")
    want = {t: sum(1 for v in sent.values() if v == t) for t in ("user", "node", "mesh")}
    have = look_into(way)
    if not done or any(have["count"].get(t, 0) < n for t, n in want.items()) or sum(have["count"].values()) < int(done[1]):
        raise Stop("Not everything arrived in the new database, so the server goes on with the old one. The new one may have a part of it now. Empty it before you try again."
                   f"\n{said[-600:]}")
    say(f"Moved {in_words(have['count'])}, and the server's history.")
    if have.get("events", 0) < int(done[2]) or have.get("power", 0) < int(done[3]):
        say("Note: some lines of the history did not come over. They are still in the copy. The accounts and computers are complete.")


def set_aside(path):
    """Take the person's own site for this name out of nginx, and note how it was. path: its file in sites-enabled or conf.d. The file itself is kept. Returns the
    note, for put_back()."""
    target = os.path.realpath(path)
    link = os.readlink(path) if os.path.islink(path) else None
    # A link can simply go. The file has to make room only if it is no link, or if ours is to have its name.
    kept = "" if link is not None and target != SITE else f"/etc/nginx/sites-available/{os.path.basename(target)}.before-virtmenu"
    n = 1
    while kept and os.path.lexists(kept):       # never over an older one
        n += 1
        kept = f"/etc/nginx/sites-available/{os.path.basename(target)}.before-virtmenu-{n}"
    note = {"path": path, "link": link, "target": target, "kept": kept}
    write(REPLACED, json.dumps(note), 0o600)    # before anything moves, so that it can be put back after a crash as well
    if link is not None:
        os.unlink(path)
    if kept:
        shutil.move(target, kept)
    return note


def put_back(note):
    """The site as it was before set_aside(). What stands in its place now is not overwritten."""
    if note["kept"] and os.path.lexists(note["kept"]) and not os.path.lexists(note["target"]):
        shutil.move(note["kept"], note["target"])
    if note["link"] is not None and not os.path.lexists(note["path"]):
        os.symlink(note["link"], note["path"])
    with contextlib.suppress(FileNotFoundError):
        os.unlink(REPLACED)


def put_site(text, instead=""):
    """Give nginx the new site, but only keep it if nginx accepts it. Otherwise everything is as it was. instead: a site of the person's that it replaces."""
    note = set_aside(instead) if instead and os.path.lexists(instead) else None
    before, linked = read(SITE), os.path.lexists(LINK)
    if before == text and linked and not note:
        return
    write(SITE, text)
    if not linked:
        os.symlink(SITE, LINK)
    test = run("nginx", "-t", check=False)
    if test.returncode:
        if before:
            write(SITE, before)
        else:
            os.unlink(SITE)
        if not linked:
            os.unlink(LINK)
        if note:
            put_back(note)
        raise Stop(f"nginx did not accept the site, so everything there is as it was before. Your other sites go on.\n{test.stderr.strip()[-800:]}")
    run("systemctl", "reload", "nginx")
    if note:
        say(f"Your own site for this name is out of nginx, and kept: {note['kept'] or note['target']}")


def certificate(name):
    """A certificate from Let's Encrypt, which certbot renews by itself. It is got through our own site on port 80, so certbot changes no site."""
    # The one that is here, wherever it is from. sudo does not always look in /snap/bin.
    certbot = shutil.which("certbot") or next((p for p in ("/snap/bin/certbot", "/usr/bin/certbot") if os.access(p, os.X_OK)), "")
    if not certbot:
        say("Installing certbot from Ubuntu…")
        run("apt-get", "install", "-y", "-q", "--no-install-recommends", "certbot")
        certbot = "certbot"
    say("Getting a certificate from Let's Encrypt…")
    if os.path.exists(f"{CERTBOT}/renewal/{name}.conf"):
        # There is one, but it has run out. certbot renews it in the way that it has noted. Asking anew would change those notes.
        r = run(certbot, "renew", "--cert-name", name, "--non-interactive", check=False)
    else:
        os.makedirs(PROOF, mode=0o755, exist_ok=True)
        os.makedirs(os.path.dirname(HOOK), exist_ok=True)
        write(HOOK, f"#!/bin/sh\n{MARK}\n# nginx only reads a renewed certificate when it reloads.\nnginx -t -q && systemctl reload nginx\n", 0o755)
        r = run(certbot, "certonly", "--webroot", "-w", PROOF, "-d", name, "--cert-name", name, "--non-interactive", "--agree-tos", "--keep-until-expiring",
                *([] if os.path.isdir(f"{CERTBOT}/accounts") and any(f for _d, _s, f in os.walk(f"{CERTBOT}/accounts")) else ["--register-unsafely-without-email"]), check=False)
    if r.returncode:
        raise Stop(f"Let's Encrypt gave no certificate for {name}. It has to reach this computer on port 80 from the internet under that name. Look at the DNS entry and your router, "
                   f"then run this again.\n{(r.stderr or r.stdout).strip()[-900:]}")
    return f"{CERTBOT}/live/{name}/fullchain.pem", f"{CERTBOT}/live/{name}/privkey.pem"


def answers(port, seconds):
    """Whether something takes connections on this port of this computer within that time."""
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        with contextlib.suppress(OSError), socket.create_connection(("127.0.0.1", port), timeout=2):
            return True
        time.sleep(1)
    return False


def install(name, user="", password="", hosts=False, replace=False, two_step=None, wayland=None, store="", way=None, take=False, updates=None):
    """All steps, one after the other. Without a DNS entry it stops after the server, and goes on from there the next time. store, way, take: see database()."""
    now = look(name)
    if now["taken"] and not replace:
        raise Stop(f"nginx has a site for {name} already: {now['taken']}. To have MeshCentral's take its place, tick “Replace the site” in virtual-virtman, or add --replace to the command. Yours is "
                   "kept and can be put back. Nothing was changed.")
    say("nginx is here" + (f", and its site for {name} will be replaced." if now["taken"] else f", and none of its sites uses {name}."))
    programs()
    move()
    port = free_port()
    was_up = run("systemctl", "is-active", "meshcentral", check=False).returncode == 0
    changed = server(name, port, two_step, wayland, updates)
    try:
        changed |= bool(database(store, way, take))
        account(user, password)
    except Stop:
        # Looking for accounts may have stopped a server that ran. It goes on as it was.
        if was_up:
            run("systemctl", "start", "meshcentral", check=False)
        raise
    pair, proof = now["pair"], PROOF
    if pair:
        say(f"Using the certificate that you have: {pair[0]}")
        proof = proof_for(pair[0], name)
        if (how := renewal(pair[0])) and how.get("installer") != "nginx" and "renew_hook" not in how and not os.path.exists(HOOK):
            say("Note: certbot renews it as before. nginx sees the new one only after a reload, so check that yours is reloaded then:  sudo certbot renew --dry-run")
    else:
        os.makedirs(PROOF, mode=0o755, exist_ok=True)
        proof = proof_for(f"{CERTBOT}/live/{name}/fullchain.pem", name)
        if not now["found"]:
            raise Stop(f"{name} has no DNS entry yet. Add one where you manage your domain, pointing to the same address as your site, wait some minutes, and run this again. "
                       "Everything until here is done and stays.")
        put_site(site(name, port, http=now["http"], proof=proof), now["taken"])
        pair = certificate(name)
    put_site(site(name, port, *pair, now["http"], now["https"], proof), now["taken"])
    # nginx first: MeshCentral asks it for the certificate when it starts.
    run("systemctl", "enable", "-q", "meshcentral")
    if changed or run("systemctl", "is-active", "meshcentral", check=False).returncode:
        say("Starting MeshCentral. The first start takes a minute or two…")
        run("systemctl", "restart", "meshcentral")
    if not answers(port, 240):
        raise Stop("MeshCentral did not start. This shows why:  journalctl -u meshcentral -n 50")
    moved()
    if hosts:
        local_name(name)
    try:
        with socket.create_connection((name, 443), timeout=6):
            pass
    except OSError:
        say(f"\nNote: this computer doesn't reach {name} itself, because many routers don't lead back in. Other computers do. To put the name into /etc/hosts here, run this again with --hosts.")
    if two_step is False:
        say(f"\nTwo-step sign-in is not required now. {RISK} To require it again, run this with --two-step on.")
    if os.path.exists(f"{PUBLIC}/c"):
        say(f"\nIf a Linux computer shows no screen, open its Terminal tab in MeshCentral and run:  wget -qO- https://{name}/c | python3")
        if json.loads(read(f"{DATA}/config.json"))["settings"]["agentDownloads"]["manifest"] == PROJECT:
            say(f"\n{RULE_HINT}:  wget -qO- https://{name}/c | python3 - rule")
    if updates == "off":
        say(f"\nThe server is not updated any more. {LOCKED} To allow it again, run this with --updates button.")
    say(f"\nMeshCentral is ready: https://{name}/")


def local_name(name):
    """A line in /etc/hosts, so that this computer finds its own server without the way over the router."""
    text = read("/etc/hosts")
    if not re.search(rf"(?m)^[^#\n]*\s{re.escape(name)}(\s|$)", text):
        write("/etc/hosts", text.rstrip("\n") + f"\n127.0.0.1 {name} # MeshCentral, by Virt Menu\n")


def remove(data=False):
    """Undo it: the site first, so that nothing leads to a server that is gone. Files that this setup did not make are left alone. Node.js stays, because
    something else may use it by now, and so does the certificate, which does no harm."""
    if ours(SITE):
        with contextlib.suppress(FileNotFoundError):
            os.unlink(LINK)
        os.unlink(SITE)
        with contextlib.suppress(ValueError):
            put_back(json.loads(read(REPLACED)))
            say("The site that you had for this name before is back.")
        if run("nginx", "-t", check=False).returncode == 0:
            run("systemctl", "reload", "nginx")
        say("The site is out of nginx. Your other sites were not touched.")
    if ours(HOOK):
        os.unlink(HOOK)
    if ours(UNIT):
        run("systemctl", "disable", "--now", "-q", "meshcentral", check=False)
        os.unlink(UNIT)
        run("systemctl", "daemon-reload")
        say("The server is stopped and starts no more.")
    text = read("/etc/hosts")
    if "# MeshCentral, by Virt Menu" in text:
        write("/etc/hosts", "".join(x for x in text.splitlines(True) if "# MeshCentral, by Virt Menu" not in x))
    kept = ""
    with contextlib.suppress(ValueError, AttributeError):       # a mistake in the settings must not keep the server from being removed
        kept = database_in(json.loads(read(f"{DATA}/config.json") or "{}"))[0]
    for home in (HOME, OLD):
        if ours(f"{home}/.virtmenu"):
            if data:
                shutil.rmtree(home)
                say(f"Its accounts, settings and computers in {home} are deleted." + (f" What it had in {SHOWN[kept]} is still there." if kept else ""))
            else:
                shutil.rmtree(f"{home}/node_modules", ignore_errors=True)
                say(f"Its accounts, settings and computers are still in {home}/meshcentral-data. Setting it up again goes on with them.")


def ask_account(may_skip=False):
    """The first account, typed in a terminal. may_skip: an empty name is fine, because there may be accounts already."""
    if any('"_id":"user/' in read(f"{home}/meshcentral-data/meshcentral.db") for home in (HOME, OLD)) or database_in(config_now())[0]:
        return "", ""                           # with a database elsewhere, account() looks there and says so if there is none
    user = input("Name for your account on MeshCentral: ").strip()
    if may_skip and not user:
        return "", ""
    if not ACCOUNT.fullmatch(user):
        raise Stop("Letters, numbers, dots and dashes only, please.")
    while True:
        password = getpass.getpass("Password for it, at least 10 characters: ")
        if len(password) >= 10 and password == getpass.getpass("The same once more: "):
            return user, password
        print("Too short, or not the same twice.")


def ask_database():
    """The way to a database that exists, typed in a terminal. The password doesn't show."""
    print("\nThe database for MeshCentral. Press Enter to take what is in brackets.")
    way = {"host": input("Computer [127.0.0.1]: ").strip(), "port": input("Port [3306]: ").strip(), "database": input("Name of the database [meshcentral]: ").strip(),
           "user": input("Its user [meshcentral]: ").strip() or "meshcentral"}
    return {**way, "password": getpass.getpass("Password of that user: ")}


def ask_two_step():
    """Whether every account must have a second step. Asked once, together with the first account."""
    print("\nTwo-step sign-in asks for a code from an authenticator app besides the password. The app takes the secret as text, too, without a camera.")
    print(RISK)
    return input("Require it? [Y/n] ").strip().lower() not in ("n", "no")


def main(argv):
    p = argparse.ArgumentParser(description="MeshCentral behind the nginx of this computer")
    p.add_argument("what", choices=("install", "check", "remove"))
    p.add_argument("name", nargs="?", default="")
    p.add_argument("--data", action="store_true", help="with remove: delete the accounts and settings, too")
    p.add_argument("--hosts", action="store_true", help="put the name into this computer's /etc/hosts")
    p.add_argument("--stdin", action="store_true", help="read the account from standard input as JSON, as virtual-virtman does")
    p.add_argument("--two-step", choices=("on", "off"), help="whether every account must have two-step sign-in. Works on a server that is there, too")
    p.add_argument("--replace", action="store_true", help="take the place of a site that nginx has for this name already. It is kept, and remove puts it back")
    p.add_argument("--updates", choices=("off", "button", "auto"), help="who may update the server. off: nobody. button: you, on its page My Server. auto: also the "
                   "server itself, at night. Left as it is unless you choose, and a new server starts with button. With off, security fixes don't come either")
    p.add_argument("--wayland", choices=("project", "off"), help="which agent Linux computers get. project: a newer one that can show Wayland desktops, "
                   "as the MeshCentral project made it. off: the older one. A new server gets project, and one that is here keeps what it has")
    p.add_argument("--database", choices=("existing", "new", "builtin"), help="where the accounts and computers are kept. existing: a MySQL or MariaDB database that you have. new: one that "
                   "is made here. builtin: MeshCentral's own file. Without this it stays as it is. An empty database gets everything that the server has now")
    p.add_argument("--database-name", default="", help="with --database new: its name, meshcentral if you don't say")
    p.add_argument("--take", action="store_true", help="with --database existing: use the accounts and computers in it, and leave this server's present ones behind")
    a = p.parse_args(argv)
    choice = {"on": True, "off": False}
    name, two_step, wayland = a.name.strip().lower(), choice.get(a.two_step), a.wayland
    if os.geteuid():
        say("Run this with sudo.")
        return 1
    try:
        if a.what == "remove":
            remove(a.data)
        elif a.what == "check":
            now = look(name)
            say(f"nginx is here, and it has a site for {name}: {now['taken']}. Setting up asks before it replaces it" if now["taken"] else f"nginx is here, and none of its sites uses {name}.")
            say(f"Place: {HOME}" + (f". What is in {OLD} moves there" if ours(f"{OLD}/.virtmenu") else ""))
            say(f"Certificate: {now['pair'][0] if now['pair'] else 'none yet for this name. Setting up gets one'}")
            say("DNS: " + (f"{name} leads to {', '.join(now['found'])}" if now["found"] else f"{name} has no entry yet"))
            say(f"Port for MeshCentral, on this computer only: {free_port()}")
            say("Nothing was changed.")
        else:
            if a.stdin:
                who = json.loads(sys.stdin.read(65536) or "{}")
                user, password, way = who.get("user", ""), who.get("password", ""), who.get("database") or {}
                if user and (not ACCOUNT.fullmatch(user) or len(password) < 10):
                    raise Stop("The account needs a name of letters and numbers, and a password of at least 10 characters.")
            else:
                now = look(name)                # before asking anything
                if now["taken"] and not a.replace:
                    say(f"This is {now['taken']} now:\n\n{read(now['taken']).strip()[:4000]}\n")
                    say(f"nginx has this site for {name} already.\nMeshCentral's can take its place. Yours is kept, and “remove” puts it back.")
                    a.replace = input("Replace it? [y/N] ").strip().lower() in ("y", "yes")
                    if not a.replace:
                        raise Stop("Nothing was changed.")
                way = ask_database() if a.database == "existing" else {}
                if way:
                    print("\nIf the database has accounts already, they are used, and you can leave the next question empty.")
                user, password = ask_account(bool(way))
                if user and two_step is None:
                    two_step = ask_two_step()
            install(name, user, password, a.hosts, a.replace, two_step, wayland, a.database, {**way, **({"database": a.database_name} if a.database_name else {})}, a.take, a.updates)
    except Stop as e:
        say(f"\n{e}")
        return 1
    except OSError as e:
        say(f"\nThis did not work: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
