#!/usr/bin/python3
"""Setup Recorder: do a fresh Ubuntu the way you like it once, and get a script that does it again.

    sudo python3 setup-recorder.py            the menu
    sudo setup-recorder start                 the same steps without the menu, see --help

How it works, and why:
Keystrokes and mouse clicks can't be played back on another computer: windows open in other places and at other speeds.
So this program compares instead. "start" notes how the fresh system looks: packages, snaps, files, desktop settings, services, accounts.
"make" looks again, and whatever is different is what you did, whether you did it in a terminal, in Settings or in App Center.
Two things can't be seen by comparing, and they are caught while you work:
  - a .deb file that you install yourself is copied when apt installs it, because it is often deleted afterwards;
  - commands in new terminals are written down, for the few that leave nothing behind that can be compared.
The result is one file, my-setup-….sh, with everything it needs inside.

It uses only what a fresh Ubuntu has: Python and its standard library.
"""
import argparse
import bisect
import fnmatch
import glob
import gzip
import hashlib
import json
import os
import pwd
import grp
import re
import shlex
import shutil
import socket
import stat
import subprocess
import sys
import tarfile
import tempfile
import time

VERSION = "1.0.0"
# SETUP_RECORDER_STATE is there for the tests
STATE = os.environ.get("SETUP_RECORDER_STATE", "/var/lib/setup-recorder")
BASE = STATE + "/before.json"        # how the system looked at the start
CHOICES = STATE + "/choices.json"    # what the user ticked or unticked, by the key of the item
DEBS = STATE + "/debs"               # .deb files that were installed by hand
COMMANDS = STATE + "/commands"       # one file for each account, written by its terminals
PROGRAM = "/usr/local/bin/setup-recorder"
APT_HOOK = "/etc/apt/apt.conf.d/00setup-recorder"
DPKG_HOOK = "/etc/dpkg/dpkg.cfg.d/setup-recorder"
TIMES = STATE + "/install-times"     # when dpkg began and ended, written by dpkg's hook
BASHRC = "/etc/bash.bashrc"
MARK = ("# >>> setup-recorder >>>", "# <<< setup-recorder <<<")

BIG = 200 * 1024 * 1024              # a single file above this is not taken unless ticked


# ---------------------------------------------------------------- small helpers

def run(*cmd, env=None, stdin=None):
    """The output of a command, or an empty string when it fails or doesn't exist. The names in the output have to be English."""
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, input=stdin, text=True, errors="replace",
                           env={**os.environ, "LC_ALL": "C.UTF-8", **(env or {})}, timeout=180)
        return p.stdout if p.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def read(path, default=""):
    try:
        with open(path, errors="surrogateescape") as f:
            return f.read()
    except OSError:
        return default


def save_json(path, data):
    """Written beside the old file and then renamed, so that a full disk or a power cut never leaves half a file."""
    with open(path + ".new", "w") as f:
        json.dump(data, f)
    os.chmod(path + ".new", 0o600)
    os.replace(path + ".new", path)


def load_json(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def size_text(n):
    for unit in ("bytes", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit in ("bytes", "KB") else f"{n:.1f} {unit}"
        n /= 1024


def plural(n, word):
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


# ---------------------------------------------------------------- what the system looks like

def people():
    """The accounts that people use: root, and those from 1000 up. {name: home}"""
    return {p.pw_name: p.pw_dir for p in pwd.getpwall()
            if (p.pw_uid == 0 or 1000 <= p.pw_uid < 60000) and os.path.isdir(p.pw_dir)}


def packages():
    out = {}
    for line in run("dpkg-query", "-W", "-f", "${binary:Package}\t${Version}\t${db:Status-Status}\n").splitlines():
        name, version, state = line.split("\t")
        if state == "installed":
            out[name] = version
    return out


def snaps():
    out = {}
    for line in run("snap", "list").splitlines()[1:]:
        f = line.split()
        if len(f) >= 6:
            out[f[0]] = {"channel": f[3].replace("…", "").rstrip("/"), "notes": f[5].split(",")}
    return out


def flatpaks():
    apps, remotes = [], []
    for line in run("flatpak", "list", "--system", "--app", "--columns=application,origin").splitlines():
        if len(line.split("\t")) == 2:
            apps.append(line.split("\t"))
    for line in run("flatpak", "remotes", "--system", "--columns=name,url,options").splitlines():
        f = line.split("\t")
        if len(f) >= 2:                 # the options are missing when there are none
            remotes.append([f[0], f[1], "no-gpg-verify" in "".join(f[2:])])
    return {"apps": apps, "remotes": remotes}


def units():
    """Services and timers: {name: [state, what the distribution would set]}"""
    out = {}
    for line in run("systemctl", "list-unit-files", "--no-legend", "--no-pager", "--plain").splitlines():
        f = line.split()
        if len(f) >= 2 and f[1] in ("enabled", "disabled", "masked"):
            out[f[0]] = [f[1], f[2] if len(f) > 2 else "-"]
    return out


def dconf(name):
    """The desktop settings of an account: {folder: {key: value}}. dconf reads its file itself, so nobody has to be signed in."""
    text = run("runuser", "-u", name, "--", "dconf", "dump", "/") if shutil.which("dconf") else ""
    out, folder = {}, "/"
    for line in text.splitlines():
        if line.startswith("[") and line.endswith("]"):
            folder = line[1:-1]
        elif "=" in line:
            key, value = line.split("=", 1)
            out.setdefault(folder, {})[key] = value
    return out


def alternatives():
    """Default programs that were chosen by hand with update-alternatives"""
    rows = (line.split() for line in run("update-alternatives", "--get-selections").splitlines())
    return {r[0]: r[2] for r in rows if len(r) == 3 and r[1] == "manual"}


def answers():
    """Questions that packages asked and that were answered, such as a licence: {name: value}"""
    out = {}
    for block in read("/var/cache/debconf/config.dat").split("\n\n"):
        f = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line and not line.startswith(" "))
        if "seen" in f.get("Flags", "") and "Name" in f:
            out[f["Name"]] = [f.get("Value", ""), f.get("Owners", "").split(",")[0].strip()]
    return out


def answer_types():
    out = {}
    for block in read("/var/cache/debconf/templates.dat").split("\n\n"):
        f = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line and not line.startswith(" "))
        out[f.get("Name", "")] = f.get("Type", "")
    return out


def password_marks():
    """Shows whether a password was changed, without keeping the password's hash itself"""
    out = {}
    for line in read("/etc/shadow").splitlines():
        f = line.split(":")
        if len(f) > 1:
            out[f[0]] = hashlib.sha256(f[1].encode(errors="surrogateescape")).hexdigest()
    return out


def settings():
    zone = os.path.realpath("/etc/localtime")
    return {"hostname": socket.gethostname(), "timezone": zone.split("/zoneinfo/")[-1] if "/zoneinfo/" in zone else ""}


# ---------------------------------------------------------------- files

# The folders that are compared. Everything else on a Ubuntu system belongs to packages, or is made anew all the time.
ROOTS = ["/etc", "/usr", "/opt", "/srv", "/var/www", "/var/spool/cron/crontabs", "/var/lib/AccountsService", "/var/lib/libvirt/qemu/nvram"]

# Files that every system makes for itself, or that are repeated in a better way than by copying them. Patterns are matched against the whole path.
NOT_FILES = """
/etc/passwd* /etc/group* /etc/shadow* /etc/gshadow* /etc/subuid* /etc/subgid* /etc/.pwd.lock /etc/hostname /etc/localtime /etc/timezone
/etc/fstab /etc/crypttab /etc/mtab /etc/machine-id /etc/adjtime /etc/resolv.conf /etc/ld.so.cache /etc/.updated /etc/alternatives/* /etc/rc?.d/*
/etc/ssl/certs/* /etc/ssl/private/ssl-cert-snakeoil.key /etc/ca-certificates.conf /etc/ssh/ssh_host_* /etc/cups/subscriptions* /etc/cups/ssl/*
/etc/apparmor.d/cache/* /etc/popularity-contest.conf /etc/udev/hwdb.bin /etc/console-setup/cached* /etc/initramfs-tools/conf.d/resume
/etc/iscsi/initiatorname.iscsi /etc/nvme/host* /etc/cloud/* /etc/apt/apt.conf.d/00setup-recorder /etc/dpkg/dpkg.cfg.d/setup-recorder /etc/apt/trusted.gpg.d/*~ *.dpkg-old *.dpkg-dist
*.dpkg-new *.dpkg-bak *.ucf-old *.ucf-dist *~ *.swp */__pycache__/* *.pyc /etc/systemd/system/snap* /etc/udev/rules.d/70-snap* /etc/dbus-1/system.d/snap*
/etc/bash.bashrc.new
/usr/local/bin/setup-recorder /usr/lib/modules/* /usr/share/mime/* /usr/share/info/dir /usr/share/applications/mimeinfo.cache
/usr/share/applications/bamf-2.index /usr/share/icons/*/icon-theme.cache /usr/share/glib-2.0/schemas/gschemas.compiled /usr/share/fonts/*/.uuid
/usr/share/*/.uuid /usr/lib/locale/* /usr/lib/*/gconv/gconv-modules.cache /usr/lib/*/gio/modules/giomodule.cache /usr/lib/*/gdk-pixbuf-2.0/*
/usr/lib/*/gtk-*/immodules.cache /usr/lib/udev/hwdb.bin /usr/src/* /usr/lib/firmware/* /usr/share/man/* /usr/local/share/man/*
""".split()

NOT_HOME = """
my-setup*.sh my-setup*.sh.archive autoinstall.yaml .cache/* */.cache/* .local/share/Trash/* .local/state/* .local/share/flatpak/* .local/share/containers/* .config/dconf/user .bash_history .python_history
.lesshst .wget-hsts .viminfo .sudo_as_admin_successful .local/share/recently-used.xbel* .local/share/gvfs-metadata/* .local/share/nautilus/tags/*
.local/share/tracker* .config/pulse/* .Xauthority .ICEauthority .xsession-errors* .config/ibus/bus/* .config/session* .config/gnome-session/*
.local/share/gnome-shell/application_state .local/share/gnome-shell/notifications .local/share/gnome-shell/session-active-history.json
.local/share/gnome-shell/gnome-overrides-migrated .config/.gsd-keyboard.settings-ported .config/gnome-initial-setup-done .config/update-notifier/*
.local/share/session_migration* .local/share/ibus-table/* .local/share/evolution/* .config/evolution/* .local/share/icc/edid-* .dbus/* .launchpadlib/*
*/__pycache__/* *.swp *~ */node_modules/.cache/* .npm/_cacache/* .cargo/registry/* snap/*/*/.cache/* snap/*/current .config/gtk-*/bookmarks.new
""".split()

# Everything here can hold a password, a key or a sign-in. It's listed and can be ticked, but it doesn't get into the script by itself.
SECRET = """
*/.ssh/id_* */.ssh/*.pem */.ssh/*.key */.gnupg/* */.local/share/keyrings/* */.netrc */.git-credentials */.aws/* */.azure/* */.kube/config
*/.config/gh/hosts.yml */.docker/config.json */.config/rclone/rclone.conf */.config/goa-1.0/* */.pgpass */.my.cnf */.claude.json */.claude/.credentials.json
*/.config/remmina/* */.local/share/remmina/* */.password-store/* *.kdbx */.config/freerdp/* */.vnc/passwd
/etc/netplan/* /etc/NetworkManager/system-connections/* /etc/ssl/private/* /etc/wireguard/* /etc/openvpn/* /etc/ppp/*-secrets /etc/letsencrypt/*
/etc/samba/*cred* /etc/cifs* /etc/*credentials* /etc/libvirt/secrets/* /etc/credstore* /etc/gdm3/*.key /etc/xrdp/*.pem /etc/NetworkManager/certs/*
""".split()
SECRET_TEXT = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY|^\s*[\"']?[\w.-]*(?:password|passwd|passphrase|\bpsk|token|secret|api[_-]?key|private[_-]?key|preshared[_-]?key)[\"']?\s*[=:]\s*[\"']?[^\s\"'#$]{4,}",
                         re.I | re.M)
# A password on a command line looks different from one in a file
SECRET_COMMAND = re.compile(r"pass(?:word|wd|phrase)?\s*[=:]|--?pass|token|secret|(api|private|preshared)[_-]?key|chpasswd|openssl passwd|Authorization|\w+://[^/\s:]+:[^@\s]+@|--key[= ]", re.I)

BROWSERS = """
.mozilla/* .config/mozilla/* .thunderbird/* .config/google-chrome* .config/chromium/* .config/BraveSoftware/* .config/microsoft-edge* .config/vivaldi* .config/opera*
snap/firefox/* snap/chromium/* snap/thunderbird/* .var/app/org.mozilla* .var/app/com.google.Chrome*
""".split()
OWN_FILES = ("Documents/", "Downloads/", "Pictures/", "Videos/", "Music/", "Public/")


def rule(patterns):
    """One regular expression for many patterns. Thousands of files are matched against them, so doing it one by one would be slow."""
    return re.compile("|".join(fnmatch.translate(p) for p in patterns)).match


not_files, not_home, secret_place, is_browser = map(rule, (NOT_FILES, NOT_HOME, SECRET, BROWSERS))


def is_secret(path):
    """The public half of a key is meant to be given away"""
    return secret_place(path) and not path.endswith(".pub")


def walk(root, skip):
    """Every file and link below root: path, stat. It stays on the disk that root is on, so data drives mounted below it are left alone."""
    try:
        device = os.stat(root).st_dev
    except OSError:
        return
    todo = [root]
    while todo:
        folder = todo.pop()
        try:
            entries = list(os.scandir(folder))
        except OSError:
            continue
        for e in entries:
            try:
                st = e.stat(follow_symlinks=False)
            except OSError:
                continue
            if stat.S_ISDIR(st.st_mode):
                # The extra "/x" asks whether everything in the folder is skipped. If so, there's no need to go in
                if st.st_dev == device and not skip(e.path + "/x"):
                    todo.append(e.path)
            elif (stat.S_ISREG(st.st_mode) or stat.S_ISLNK(st.st_mode)) and not skip(e.path):
                yield e.path, st


def digest(path):
    """The MD5 of a file, the same sum that dpkg keeps, so that both can be compared. A link is told by where it points."""
    try:
        if os.path.islink(path):
            return "link:" + os.readlink(path)
        if path == BASHRC:                      # our own lines in it don't count as a change
            return hashlib.md5(without_block(read(path)).encode(errors="surrogateescape")).hexdigest()
        h = hashlib.md5()
        with open(path, "rb") as f:
            while chunk := f.read(1 << 20):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return ""


def scan(accounts):
    """{path: [time of the last change, size, sum or ""]} for all compared files.
    Files outside /usr that are small get a sum, so that a file that was only touched doesn't count. In /usr dpkg has the sums already."""
    out = {}

    def add(root, skip):
        for path, st in walk(root, skip):
            if "\n" in path:
                continue
            small = st.st_size < 1 << 20 and not path.startswith("/usr/")
            out[path] = [st.st_ctime, st.st_size, digest(path) if small else "", stat.S_IMODE(st.st_mode), st.st_uid, st.st_gid]
    for root in ROOTS:
        add(root, not_files)
    for home in accounts.values():
        if home != "/":
            add(home, lambda p, n=len(home) + 1: not_home(p[n:]))
    return out


def usr(path):
    """Old packages still name /lib and /bin, which are links into /usr now"""
    return "/usr" + path if path.startswith(("/lib/", "/lib64/", "/bin/", "/sbin/")) else path


class Dpkg:
    """Which file belongs to which package, and what it looked like when the package put it there"""

    def __init__(self):
        self.owner, self.sums = {}, {}
        for path in glob.glob("/var/lib/dpkg/info/*.list"):
            package = os.path.basename(path)[:-5]
            for line in read(path).splitlines():
                self.owner[usr(line)] = package
        for path in glob.glob("/var/lib/dpkg/info/*.md5sums"):
            for line in read(path).splitlines():
                self.sums[usr("/" + line[34:])] = line[:32]
        # The settings files of packages have their sums in another place, and those that "ucf" looks after in a third
        for m in re.finditer(r"^ (/\S.*?) ([0-9a-f]{32})( obsolete)?$", read("/var/lib/dpkg/status"), re.M):
            self.sums[usr(m[1])] = m[2]
        self.ucf = {line[34:].strip(): line[:32] for line in read("/var/lib/ucf/hashfile").splitlines()}

    def untouched(self, path, link):
        """True when the file is as its package made it. A package's link has no sum, so it counts as untouched."""
        if path in self.owner and (link or path not in self.sums):
            return not path.startswith("/etc/")
        known = self.sums.get(path) or self.ucf.get(path)
        return bool(known) and digest(path) == known


def install_times(late):
    """When packages were being installed, as sorted (from, to). Files that appear in those moments were made by the packages, not by you.
    Our own hook writes these times. dpkg's log has them too, but in local time, which is wrong as soon as someone changes the time zone.
    So the log is only used for what happened before a late start."""
    spans, begun = [], None
    for line in read(TIMES).splitlines():
        kind, t = line.split()
        if kind == "begin":
            begun = float(t)
        elif begun is not None:
            spans.append([begun, float(t)])
            begun = None
    # Hardly anything is added at the ends. Someone can be quick to change a file afterwards, and to lose that is worse than to take a file too many
    return sorted([(a, b + 0.05) for a, b in spans] + [(a - 1, b + 1) for a, b in (logged_times() if late else [])])


def logged_times():
    stamps = []
    for path in glob.glob("/var/log/dpkg.log*"):
        try:
            with (gzip.open if path.endswith(".gz") else open)(path, "rt", errors="replace") as f:
                last = None
                for line in f:
                    if line[:19] != last:
                        last = line[:19]
                        try:
                            stamps.append(time.mktime(time.strptime(last, "%Y-%m-%d %H:%M:%S")))
                        except ValueError:
                            pass
        except OSError:
            pass
    spans = []
    for t in sorted(stamps):
        # Steps of one installation follow each other closely. A pause of more than 20 seconds may already be you working.
        if spans and t - spans[-1][1] <= 20:
            spans[-1][1] = t
        else:
            spans.append([t, t])
    return spans


def in_times(spans, t):
    i = bisect.bisect_right(spans, (t, float("inf"))) - 1
    return i >= 0 and spans[i][0] <= t <= spans[i][1]


# ---------------------------------------------------------------- start and stop

def look():
    """Everything that is compared"""
    accounts = people()
    return {
        "version": VERSION, "time": time.time(), "people": accounts, "packages": packages(), "manual": run("apt-mark", "showmanual").split(),
        "holds": run("apt-mark", "showhold").split(), "archs": run("dpkg", "--print-foreign-architectures").split(), "snaps": snaps(), "flatpaks": flatpaks(),
        "units": units(), "dconf": {n: dconf(n) for n in accounts}, "alternatives": alternatives(), "answers": answers(), "marks": password_marks(),
        "users": {p.pw_name: [p.pw_uid, p.pw_gid, p.pw_gecos, p.pw_dir, p.pw_shell] for p in pwd.getpwall()},
        "groups": {g.gr_name: [g.gr_gid, g.gr_mem] for g in grp.getgrall()}, "settings": settings(),
        "fstab": read("/etc/fstab").splitlines(), "crypttab": read("/etc/crypttab").splitlines(),
        "files": scan(accounts),
    }


def without_block(text):
    return re.sub(re.escape(MARK[0]) + r".*?" + re.escape(MARK[1]) + r"\n?", "", text, flags=re.S)


# Runs in every new bash. After each command it writes: time, result, folder, command, each ended by a zero byte, because commands can have several lines.
# It's added after what is there, since the terminal uses PROMPT_COMMAND too. The first prompt only notes where the history stands.
SHELL_BLOCK = MARK[0] + r"""
# Writes down the commands you type, for Setup Recorder. "sudo setup-recorder stop" takes these lines out again.
if [ -n "$PS1" ] && [ -w "@DIR@/$EUID" ]; then
    __setup_recorder() {
        local result=$? line number
        line=$(HISTTIMEFORMAT= builtin history 1)
        # The line is a number, spaces, and the command. A new account has no history yet, which counts as 0
        number=${line#"${line%%[0-9]*}"}
        number=${number%%[!0-9]*}
        : "${number:=0}"
        if [ -n "${__setup_recorder_last+x}" ] && [ "$number" != "$__setup_recorder_last" ]; then
            printf '%s\0%s\0%s\0%s\0' "$EPOCHSECONDS" "$result" "$PWD" "${line#"${line%%[0-9]*}$number"}" >> "@DIR@/$EUID"
        fi
        __setup_recorder_last=$number
        return $result
    }
    PROMPT_COMMAND=("${PROMPT_COMMAND[@]:-:}" __setup_recorder)
fi
""" + MARK[1] + "\n"

# apt gives the names of the files that it is about to install. Files that you brought yourself are not in apt's own folder, and only those are kept.
# "|| true" everywhere: whatever happens here, it must never stop an installation. The steps are in a file of their own, because apt's settings can't hold quotes.
HOOK = """// Keeps a copy of .deb files that you install yourself, for Setup Recorder. "sudo setup-recorder stop" removes this file.
DPkg::Pre-Install-Pkgs { "if [ -f @KEEP@ ]; then sh @KEEP@ || true; else cat > /dev/null; fi"; };
"""
KEEP = STATE + "/keep-debs.sh"
KEEP_LINES = """while read -r f; do
    case $f in
        /var/cache/apt/archives/*) ;;
        *.deb) cp -f -- "$f" "@DEBS@/" || true ;;
    esac
done
"""

# dpkg itself runs these before and after every change, so that a plain "dpkg -i" is seen as well. It stops when such a command fails, so they never fail.
DPKG_LINES = """# Notes when packages are installed, for Setup Recorder. "sudo setup-recorder stop" removes this file.
pre-invoke=(echo begin $(date +%s.%N) >> @TIMES@) 2> /dev/null || true
post-invoke=(echo end $(date +%s.%N) >> @TIMES@) 2> /dev/null || true
"""


def install_hooks():
    os.makedirs(DEBS, exist_ok=True)
    os.makedirs(COMMANDS, exist_ok=True)
    os.chmod(STATE, 0o711)          # others may reach their own command file, and see nothing else
    os.chmod(COMMANDS, 0o711)
    os.chmod(DEBS, 0o700)
    for name in people():
        p = pwd.getpwnam(name)
        path = f"{COMMANDS}/{p.pw_uid}"
        with open(path, "a"):
            pass
        os.chmod(path, 0o600)
        os.chown(path, p.pw_uid, p.pw_gid)
    with open(APT_HOOK, "w") as f:
        f.write(HOOK.replace("@KEEP@", KEEP))
    with open(KEEP, "w") as f:
        f.write(KEEP_LINES.replace("@DEBS@", DEBS))
    with open(DPKG_HOOK, "w") as f:
        f.write(DPKG_LINES.replace("@TIMES@", TIMES))
    text = without_block(read(BASHRC))
    if text:
        # In place and not renamed, so that the owner and the rights stay
        with open(BASHRC, "w", errors="surrogateescape") as f:
            f.write(text + ("" if text.endswith("\n") else "\n") + SHELL_BLOCK.replace("@DIR@", COMMANDS))
    me = os.path.abspath(__file__)
    if me != PROGRAM:               # a copy that stays, because this one may be on a USB stick
        shutil.copyfile(me, PROGRAM)
        os.chmod(PROGRAM, 0o755)


def remove_hooks():
    for path in (APT_HOOK, DPKG_HOOK):
        if os.path.exists(path):
            os.remove(path)
    text = read(BASHRC)
    if MARK[0] in text:
        with open(BASHRC, "w", errors="surrogateescape") as f:
            f.write(without_block(text))


def recording():
    return os.path.exists(APT_HOOK)


def start(late=False):
    print("Looking at the system as it is now. This takes up to a minute ...", flush=True)
    os.makedirs(STATE, exist_ok=True)
    now = look()
    if late:
        now = as_installed(now)
    save_json(BASE, now)
    save_json(CHOICES, {})
    for old in (DEBS, COMMANDS):
        shutil.rmtree(old, ignore_errors=True)
    if os.path.exists(TIMES):
        os.remove(TIMES)
    install_hooks()
    print(f"""
Recording. Set this computer up the way you like it, in terminals, in Settings, in App Center, wherever you want.

  - Open a new terminal for commands. Those that are open already are not written down.
  - You can restart the computer in between. Recording goes on.
  - When everything is as you want it:  sudo setup-recorder
""")


def installed_when():
    """When Ubuntu was installed: the installer's own log ends then. The machine's ID is the next best thing, made at the first start."""
    times = [os.stat(p).st_mtime for p in glob.glob("/var/log/installer/*") if os.path.isfile(p)]
    if times:
        return max(times)
    try:
        return os.stat("/etc/machine-id").st_mtime
    except OSError:
        return time.time()


def as_installed(now):
    """For a start that comes too late: works out from Ubuntu's own logs how the system must have looked after the installation.
    It's less exact than a start at the right time, because first starts and updates write files too."""
    since = installed_when()
    before = set(now["packages"])
    manual = set(now["manual"])
    for path in glob.glob("/var/log/apt/history.log*"):
        try:
            with (gzip.open if path.endswith(".gz") else open)(path, "rt", errors="replace") as f:
                blocks = f.read().split("\n\n")
        except OSError:
            continue
        for block in blocks:
            m = re.search(r"^Start-Date: (\S+)\s+(\S+)", block, re.M)
            if not m or time.mktime(time.strptime(" ".join(m.groups()), "%Y-%m-%d %H:%M:%S")) < since:
                continue
            for kind, text in re.findall(r"^(Install|Remove|Purge): (.*)$", block, re.M):
                for name, arch, auto in re.findall(r"([^\s,()]+):(\w+) \([^)]*?(automatic)?\)", text):
                    names = {name, f"{name}:{arch}"}
                    if kind == "Install":
                        before -= names
                        manual -= names
                    else:
                        before.add(name)
    now["packages"] = {n: "" for n in before}
    now["manual"] = sorted(manual)
    now["files"] = {p: f for p, f in now["files"].items() if f[0] <= since}
    now["dconf"] = {}
    # The snaps that Ubuntu itself brings lie in a folder of their own from the installation on
    seeds = {os.path.basename(p).split("_")[0] for p in glob.glob("/var/lib/snapd/seed/snaps/*.snap") + glob.glob("/var/lib/snapd/seed/systems/*/snaps/*.snap")}
    seeds |= set(re.findall(r"^\s*(?:- )?name: (\S+)", read("/var/lib/snapd/seed/seed.yaml"), re.M))
    now["snaps"] = {n: s for n, s in now["snaps"].items() if n in seeds}
    now["flatpaks"] = {"apps": [], "remotes": []}
    # Services: switching one on or blocking it makes a link, and the link has a date. Switching one off leaves nothing, but the helper of Ubuntu's packages
    # keeps a list of what they had switched on
    linked = {}
    for path, st in walk("/etc/systemd/system", lambda p: False):
        if stat.S_ISLNK(st.st_mode):
            linked[os.path.basename(path)] = max(st.st_ctime, linked.get(os.path.basename(path), 0))
    for name, (state, _) in list(now["units"].items()):
        if linked.get(name, 0) > since or state == "disabled" and os.path.exists(f"/var/lib/systemd/deb-systemd-helper-enabled/{name}.dsh-also"):
            del now["units"][name]
    now["alternatives"], now["answers"], now["holds"], now["archs"] = {}, {}, [], [a for a in now["archs"] if a == "i386"]
    usual = {"adm", "cdrom", "sudo", "dip", "plugdev", "users", "lpadmin", "sambashare", "lxd"}
    first = {n for n, u in now["users"].items() if u[0] == 1000}
    # The installer makes one account, so all others that people use were made later
    for name in [n for n in now["people"] if n != "root" and n not in first]:
        del now["users"][name], now["people"][name]
    now["groups"] = {g: v for g, v in now["groups"].items() if not 1000 < v[0] < 60000}
    for key, path in (("hostname", "/etc/hostname"), ("timezone", "/etc/localtime")):
        if os.path.lexists(path) and os.lstat(path).st_ctime > since:
            now["settings"][key] = ""
    now["groups"] = {g: [i, [m for m in members if g in usual or m not in first]] for g, (i, members) in now["groups"].items()}
    # Drives that the installer never mounts were added later
    now["fstab"] = [x for x in now["fstab"] if x.startswith("#") or len(x.split()) < 2 or x.split()[1] in ("/", "/boot", "/boot/efi", "/home", "none", "swap")]
    now["time"], now["late"] = since, True
    return now


# ---------------------------------------------------------------- compare

def item(part, group, name, key, data, on=True, note="", size=0):
    """One thing that can be ticked. "on" is what this program suggests, and the user's own choice comes before it."""
    return {"part": part, "group": group, "name": name, "key": key, "data": data, "on": on, "note": note, "size": size}


PARTS = [("packages", "Programs from Ubuntu's packages"), ("removed", "Programs you removed"), ("snaps", "Snaps and Flatpaks"), ("system", "System settings"),
         ("files", "Files of the system"), ("home", "Files in home folders"), ("desktop", "Desktop settings"), ("services", "Services"),
         ("accounts", "Accounts and groups"), ("commands", "Commands you typed"), ("secrets", "Passwords, keys and sign-ins")]


def compare(base, now):
    """Everything that is different, as a list of items"""
    items = []
    add = lambda *a, **k: items.append(item(*a, **k))
    old, new = base["packages"], now["packages"]
    bare = lambda n: n.split(":")[0]

    # ---- packages
    debs = saved_debs(new)
    wanted = [p for p in now["manual"] if p not in base["manual"]]
    named = {n if n in new else next((x for x in new if bare(x) == n), None) for n in wanted} - {None}
    source = where_from(sorted(named))
    for name in sorted(named):
        kernel = re.match(r"linux-(image|modules|headers|tools)-\d", name)
        if name in debs and not source.get(name):
            add("packages", "Installed from a .deb file", f"{name} {new[name]}", "deb:" + name, {"name": name, "file": debs[name]}, size=os.path.getsize(debs[name]))
        elif not source.get(name):
            add("packages", "Not in any package source, and its .deb file is gone", name, "deb:" + name, {"name": name, "file": ""}, on=False,
                note="put the .deb file into " + DEBS + " and look again")
        else:
            add("packages", "Installed" if name not in old else "Was there, and you asked for it by name", name, "package:" + name, {"name": name},
                on=not kernel, note="a kernel of one version only" if kernel else "")
    for name in sorted(set(old) - set(new)):
        # Old kernels and libraries go by themselves when the system is updated. Only what wasn't replaced was removed by someone.
        by_itself = re.match(r"linux-.*\d+\.\d+", name) or re.match(r"lib", bare(name)) or bare(name) in map(bare, new)
        if not by_itself:
            add("removed", "Packages", name, "remove:" + name, {"name": name})
    for a in sorted(set(now["archs"]) - set(base["archs"])):
        add("packages", "Other processor types", a, "arch:" + a, {"arch": a})
    for h in sorted(set(now["holds"]) - set(base["holds"])):
        add("packages", "Held at one version", h, "hold:" + h, {"hold": h}, note="the new computer holds the version it gets")
    types = answer_types()
    for name, (value, owner) in sorted(now["answers"].items()):
        if base["answers"].get(name, [None])[0] != value and types.get(name) in ("boolean", "select", "string", "multiselect") and bare(owner) in {bare(n) for n in named}:
            add("packages", "Answers to questions that packages asked", f"{name} = {value}", "answer:" + name, {"answer": f"{owner} {name} {types[name]} {value}"},
                on=not SECRET_TEXT.search(f"{name}={value}"))

    # ---- snaps and flatpaks
    for name, s in sorted(now["snaps"].items()):
        was = base["snaps"].get(name)
        if not was and not {"base", "snapd", "core"} & set(s["notes"]) and name != "snapd":
            mode = next((m for m in ("classic", "devmode") if m in s["notes"]), "")
            add("snaps", "Snaps", name + (f" ({mode})" if mode else ""), "snap:" + name, {"snap": name, "channel": s["channel"], "mode": mode})
        elif was and was["channel"] != s["channel"]:
            add("snaps", "Snaps", f"{name}: channel {s['channel']}", "snap:" + name, {"snap": name, "channel": s["channel"], "mode": ""})
        if "held" in s["notes"] and "held" not in (was or {"notes": []})["notes"]:
            add("snaps", "Updates held back", name, "snaphold:" + name, {"snaphold": name})
    for name in sorted(set(base["snaps"]) - set(now["snaps"])):
        add("removed", "Snaps", name, "snapremove:" + name, {"snap": name})
    for name, url, unsigned in now["flatpaks"]["remotes"]:
        if [name, url, unsigned] not in base["flatpaks"]["remotes"]:
            add("snaps", "Flatpak sources", f"{name} ({url})", "remote:" + name, {"remote": name, "url": url, "unsigned": unsigned, "gpg": f"/var/lib/flatpak/repo/{name}.trustedkeys.gpg"})
    for app, origin in now["flatpaks"]["apps"]:
        if [app, origin] not in base["flatpaks"]["apps"]:
            add("snaps", "Flatpaks", app, "flatpak:" + app, {"flatpak": app, "origin": origin})

    # ---- system settings
    for key, label in (("hostname", "Name of the computer"), ("timezone", "Time zone")):
        if now["settings"][key] and now["settings"][key] != base["settings"][key]:
            add("system", "This computer", f"{label}: {now['settings'][key]}", key, {key: now["settings"][key]})
    for name, path in sorted(now["alternatives"].items()):
        if base["alternatives"].get(name) != path:
            add("system", "Default programs", f"{name}: {path}", "alternative:" + name, {"alternative": name, "path": path})
    for table in ("fstab", "crypttab"):
        for line in now[table]:
            if line.strip() and not line.startswith("#") and line not in base[table]:
                add("system", f"Lines added to /etc/{table}", " ".join(line.split()), f"{table}:{line}", {table: line},
                    note="left out on a computer that doesn't have this drive", on=not SECRET_TEXT.search(line.replace(",", "\n")))

    # ---- services
    owners = {}
    for name, (state, preset) in sorted(now["units"].items()):
        was = base["units"].get(name)
        if name.startswith("snap") or "@." in name and state == "disabled":
            continue
        # A new service that is as its package sets it needs no line. One without a package has to be switched on
        yours = state == "enabled" and any(os.path.isfile(f"{d}/{name}") and not os.path.islink(f"{d}/{name}") for d in ("/etc/systemd/system", "/usr/local/lib/systemd/system"))
        if was and was[0] != state or not was and (yours or state != preset and not (state == "disabled" and preset != "enabled")):
            owners[name] = state
    for name, state in owners.items():
        add("services", {"enabled": "Switched on", "disabled": "Switched off", "masked": "Blocked"}[state], name, "unit:" + name, {"unit": name, "state": state})

    # ---- accounts. Those that a package makes for itself are made again by the package, and the script then only finds that they exist
    for name, (uid, gid, about, home, shell) in sorted(now["users"].items()):
        if name not in base["users"]:
            person = 1000 <= uid < 60000
            add("accounts", "New accounts" if person else "Accounts of services", name, "user:" + name,
                {"user": name, "system": not person, "about": about, "home": home, "shell": shell}, on=person,
                note="gets no password, set one with: sudo passwd " + name if person else "normally made by its package")
        elif base["users"][name][4] != shell:
            add("accounts", "Shells", f"{name}: {shell}", "shell:" + name, {"shell": shell, "of": name})
    for name, (gid, members) in sorted(now["groups"].items()):
        if name not in base["groups"] and name not in now["users"]:
            add("accounts", "New groups", name, "group:" + name, {"group": name, "system": gid < 1000}, on=gid >= 1000 or bool(members))
        for m in members:
            if m not in base["groups"].get(name, [0, []])[1] and m in now["people"]:
                add("accounts", "Members of groups", f"{m} in {name}", f"member:{name}:{m}", {"member": m, "in": name})
    shadow = {f[0]: f[1] for f in (x.split(":") for x in read("/etc/shadow").splitlines()) if len(f) > 1}
    for name in now["people"]:
        if now["marks"].get(name) != base["marks"].get(name) and shadow.get(name, "!")[:1] not in "!*":
            add("secrets", "Passwords of accounts", f"{name}'s password, scrambled", "password:" + name, {"password": shadow[name], "of": name}, on=False)

    # ---- desktop settings
    for name, folders in now["dconf"].items():
        before = base["dconf"].get(name, {})
        for folder in sorted(set(folders) | set(before)):
            for key in sorted(set(folders.get(folder, {})) | set(before.get(folder, {}))):
                value = folders.get(folder, {}).get(key)
                if value == before.get(folder, {}).get(key):
                    continue
                noise = re.search(r"window-(size|state|height|width|maximized)|last-|-timestamp|^(is-)?maximized$|check-timestamp|migrated", key) or folder.startswith("org/gnome/evolution-data-server")
                secret = SECRET_TEXT.search(f"{key}={value}") if value else None
                add("secrets" if secret else "desktop", "Desktop settings" if secret else ("/".join(folder.split("/")[:4]) + (f" of {name}" if len(now["people"]) > 2 or name == "root" else "")),
                    f"{folder}/{key}" + (" (back to normal)" if value is None else "" if secret else f" = {value[:60]}"), f"dconf:{name}:{folder}:{key}",
                    {"dconf": name, "folder": folder, "key": key, "value": value}, on=not noise and not secret, note="where a window was" if noise else "")

    items += compare_files(base, now)
    items += typed()
    return items


def where_from(names):
    """{package: True when a package source offers it}. A .deb that was installed by hand is only in /var/lib/dpkg/status."""
    out, name = {}, None
    text = run("apt-cache", "policy", *names) if names else ""
    for line in text.splitlines():
        if line and not line.startswith(" "):
            name = line.rstrip(":")
        elif name and re.match(r"\s+(-?\d+) (?!/var/lib/dpkg/status)\S+", line) and "://" in line or name and re.match(r"\s+-?\d+ (file|cdrom|copy):", line):
            out[name] = True
    return out


def saved_debs(installed):
    """{package: .deb file}, from the copies that apt's hook made, and from the usual places for a dpkg -i, which has no hook"""
    out = {}
    places = [DEBS] + [h + "/" + d for h in people().values() for d in ("", "Downloads", "Desktop")]
    for place in places:
        for path in sorted(glob.glob(place + "/*.deb")):
            f = run("dpkg-deb", "-f", path, "Package", "Version", "Architecture")
            d = dict(line.split(": ", 1) for line in f.splitlines() if ": " in line)
            name, version = d.get("Package", ""), d.get("Version")
            for full in (name, f"{name}:{d.get('Architecture')}"):
                if installed.get(full) == version:
                    out.setdefault(full, path)
    return out


def compare_files(base, now):
    items, dpkg, spans, ids = [], Dpkg(), install_times(base.get("late")), disk_ids()
    homes = sorted(((h, n) for n, h in now["people"].items() if h != "/"), key=lambda x: -len(x[0]))
    for path, (changed, size, total, mode, uid, gid) in sorted(now["files"].items()):
        was = base["files"].get(path)
        if was and was[1:] == [size, total, mode, uid, gid] and (total or was[0] == changed):
            continue
        link = os.path.islink(path)
        by_package = in_times(spans, changed)
        home = next(((h, n) for h, n in homes if path.startswith(h + "/")), None)
        if not home:
            if was and path.startswith("/usr/") and by_package and path in dpkg.owner or dpkg.untouched(path, link):
                continue
            # Links here are how systemd remembers which service is on, and update-alternatives which program is the default. Other parts repeat those
            if link and (path.startswith(("/etc/systemd/system/", "/etc/systemd/user/")) or os.readlink(path).startswith("/etc/alternatives/")):
                continue
        if size == os.path.getsize(__file__) and digest(path) == digest(__file__):       # this program itself, wherever it was started from
            continue
        note, on, part = "", True, "home" if home else "files"
        if home:
            short = path[len(home[0]) + 1:]
            top = short.split("/")
            depth = 3 if short.startswith((".local/share/", ".var/app/")) else 2 if top[0] in (".config", ".local", "snap") else 1
            group = "/".join(top[:depth]) if len(top) > 1 else "Single files"
            group = f"~{home[1]}: {group}" if len(homes) > 1 else group
            data = {"home": home[1], "path": path, "short": short}
            # A new account starts with copies of /etc/skel, and gets them on the new computer too
            if home[1] not in base["people"] and digest(path) == digest("/etc/skel/" + short) != "":
                continue
            if is_browser(short):
                group, on, note = f"Browsers and mail of {home[1]}", False, "holds sign-ins and history"
            elif short.startswith(OWN_FILES):
                on, note = False, "your own files, not a setting"
            elif short.endswith((".deb", ".iso", ".run")):
                on, note = False, "something to install from; .deb files that you installed are in the script anyway"
            elif is_secret(path):
                part, on = "secrets", False
        else:
            top = path.split("/")
            group = "/".join(top[:3 if top[1] != "usr" or top[2] != "local" else 4])
            group = "Single files in /etc" if group == path else group
            data = {"path": path}
            apt = path.startswith(("/etc/apt/", "/usr/share/keyrings/"))
            data["apt"] = apt
            if is_secret(path):
                part, on = "secrets", False
            elif path.startswith("/etc/virtmenu/"):
                on, note = False, "Virt Menu's own settings backup is better for this"
            elif by_package and not apt:
                # The packages make these again. They're shown, because you may have changed a file while something was being installed
                group, on, note = "Made while packages were being installed", False, "the package makes it again"
        if part != "secrets" and not link and size < 1 << 18:
            text = read(path)
            if SECRET_TEXT.search(text) and not dpkg_example(text):
                part, on = "secrets", False
            elif not home and any(i in text for i in ids):
                note = "names a drive of this computer by its ID"
                on = False
        if size > BIG:
            on, note = False, "very big"
        if part == "secrets":
            group = "Files that hold or may hold a password or a key"
        items.append(item(part, group, path, "file:" + path, data, on=on, note=note, size=0 if link else size))
    # ---- files that are gone
    if base.get("late"):                # there's no list of files from the start, but dpkg knows which settings files its packages brought
        for path in sorted(p for p in dpkg.sums if p.startswith("/etc/") and p in dpkg.owner and not os.path.lexists(p)):
            items.append(item("files", "Deleted", path, "gone:" + path, {"gone": path}, on=False, note="a program had brought it, and it's not there now"))
    removed = set(base["packages"]) - set(now["packages"])
    for path in sorted(set(base["files"]) - set(now["files"])):
        if path.startswith(("/etc/", "/usr/local/", "/opt/")) and not path.startswith(("/etc/systemd/system/", "/etc/systemd/user/")):
            # Still in the list of a package that is there: then a person deleted it. In no list: it may have gone with a package that was removed
            unsure = path not in dpkg.owner and bool(removed)
            items.append(item("files", "Deleted", path, "gone:" + path, {"gone": path}, on=not unsure, note="may have gone with a program you removed" if unsure else ""))
    return items


def dpkg_example(text):
    """Settings files are full of examples such as "#password = secret". Only lines that count are looked at."""
    lines = "\n".join(x for x in text.splitlines() if not x.lstrip().startswith(("#", ";", "//")))
    return not SECRET_TEXT.search(lines)


def disk_ids():
    """The IDs of this computer's drives. A settings file that names one doesn't fit another computer, nor this one after a wipe."""
    try:
        return [i for i in os.listdir("/dev/disk/by-uuid") if len(i) >= 8]
    except OSError:
        return []


# What the first word of a command says about it. These leave something that the comparison finds, so repeating them would do it twice
SEEN = set("""apt apt-get aptitude dpkg snap flatpak add-apt-repository apt-add-repository apt-mark gsettings dconf systemctl usermod adduser useradd groupadd
addgroup gpasswd deluser userdel passwd chsh hostnamectl timedatectl localectl update-alternatives nano vi vim nvim gedit gnome-text-editor code micro emacs tee cp mv ln
mkdir touch chmod chown rm rmdir sed install update-grub update-initramfs crontab visudo gnome-extensions locale-gen debconf-set-selections dpkg-reconfigure
update-desktop-database wget curl gpg ufw apt-key unzip tar git""".split())
# These only look, or only matter at that moment
LOOKED = set("""ls cd cat less more pwd echo clear exit history top htop man which whereis type file find grep df du free uname whoami id ps kill killall lsblk
lspci lsusb lscpu ip ping ss dmesg journalctl su bash sh logout reboot poweroff shutdown setup-recorder neofetch fastfetch head tail stat tree apt-cache dpkg-query
nvidia-smi sensors glxinfo date uptime mount umount fdisk blkid watch sync true""".split())


def bare_command(command):
    """The command without what stands in quotes, so that a ";" inside a text isn't taken for the end of a step"""
    return re.sub(r"'[^']*'|\"(?:\\.|[^\"\\])*\"", "''", command)


def outside(command):
    """True when it names a place that isn't compared, such as /boot or most of /var"""
    paths = re.findall(r"(?<![\w.:/])(/(?:var|boot|mnt|media|home|root|srv|lib)\b[^\s;|&>'\"]*)", command)
    known = tuple(ROOTS) + tuple(people().values())
    if "/etc/fstab" in command:         # those lines are compared, and the places in them are not touched by the command
        return False
    return any(not p.startswith(known) and not p.startswith(("/var/log", "/var/cache")) for p in paths)


def typed():
    """The commands from the terminals. What the comparison can't see is offered, never ticked by itself: a command can do anything, and only you know if it fits."""
    rows, out, seen = [], [], set()
    for path in glob.glob(COMMANDS + "/*"):
        try:
            owner = pwd.getpwuid(int(os.path.basename(path))).pw_name
            # Not through a link: the file belongs to a user, and this runs as root
            with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), errors="replace") as f:
                parts = f.read().split("\0")
        except (OSError, ValueError, KeyError):
            continue
        for i in range(0, len(parts) - 3, 4):
            rows.append((int(parts[i]), i, parts[i + 1], parts[i + 2], parts[i + 3].strip(), owner))
    # "i" keeps the order of commands within one second
    for when, _, result, folder, command, owner in sorted(rows):
        # The first word of every step of the command, because "echo x | sudo tee y" and "a && b" have more than one
        steps = [[w for w in x.split() if w not in ("sudo", "env", "time") and not w.startswith("-") and not re.match(r"\w+=", w)] for x in re.split(r"\|\|?|&&|;|\n", bare_command(command))]
        firsts = {os.path.basename(x[0]) for x in steps if x}
        if firsts <= LOOKED or "setup-recorder" in command:
            continue
        key = f"command:{owner}:{folder}:{command}"
        if key in seen:
            continue
        seen.add(key)
        secret, piped = SECRET_COMMAND.search(command), re.search(r"\|\s*(sudo\s+)?(\S*/)?(ba|z|da)?sh\b", command)
        group = "Failed" if result != "0" else "The comparison finds what these did" if firsts <= SEEN | LOOKED | {"echo", "printf", "false", "ssh-keygen"} and not piped and not outside(command) else "Look at these: they may have done something the comparison can't see"
        name = command.replace("\n", " ; ")
        out.append(item("secrets" if secret else "commands", "Commands with a password or key in them" if secret else group, f"{owner}: {name[:150]}", key,
                        {"command": command, "folder": folder, "of": owner, "time": when}, on=False))
    return out


# ---------------------------------------------------------------- the script

def main_user():
    """The person the setup belongs to: whoever called sudo, otherwise the first account"""
    name = os.environ.get("SUDO_USER", "")
    if name and name != "root":
        return name
    return next((p.pw_name for p in sorted(pwd.getpwall(), key=lambda p: p.pw_uid) if 1000 <= p.pw_uid < 60000), "root")


def build(items, target):
    """Puts everything that is ticked into one file. It is a shell script, followed by an archive that the script unpacks for itself."""
    chosen = [i for i in items if i["on"]]
    pick = lambda key, part=None: [i["data"] for i in chosen if key in i["data"] and (part is None or i["part"] == part)]
    work = tempfile.mkdtemp(prefix="setup-recorder-", dir="/var/tmp")
    missing = []
    try:
        tree = work + "/my-setup"
        for d in ("debs", "keys", "files/system", "files/apt", "files/home", "desktop"):
            os.makedirs(f"{tree}/{d}")
        rights = {"system": [], "apt": [], "home": []}

        def take(path, kind, inside):
            """Copies one file and writes down its rights and its owner by name, because numbers differ between computers"""
            goal = f"{tree}/files/{kind}/{inside}"
            try:
                st = os.lstat(path)
                os.makedirs(os.path.dirname(goal), exist_ok=True)
                if path == BASHRC:
                    with open(goal, "w", errors="surrogateescape") as f:
                        f.write(without_block(read(path)))
                else:
                    shutil.copy2(path, goal, follow_symlinks=False)
            except OSError as e:
                missing.append(f"{path}: {e.strerror}")
                return
            try:
                user, group = pwd.getpwuid(st.st_uid).pw_name, grp.getgrgid(st.st_gid).gr_name
            except KeyError:
                user, group = "root", "root"
            rights[kind].append(f"{'-' if stat.S_ISLNK(st.st_mode) else oct(stat.S_IMODE(st.st_mode))[2:]}\t{user}\t{group}\t{inside}")

        def folders(path, top, kind, prefix):
            """The rights of the folders on the way, such as ~/.ssh. They are only used for folders that the script has to make"""
            d = os.path.dirname(path)
            while d.startswith(top + "/") and d != "/":
                try:
                    st = os.stat(d)
                    line = f"{oct(stat.S_IMODE(st.st_mode))[2:]}\t{pwd.getpwuid(st.st_uid).pw_name}\t{grp.getgrgid(st.st_gid).gr_name}\t{prefix}{d[len(top) + 1:]}/"
                    if line not in seen_folders:
                        seen_folders.add(line)
                        rights[kind].append(line)
                except (OSError, KeyError):
                    pass
                d = os.path.dirname(d)
        seen_folders = set()
        homes, system_paths = people(), []
        for d in [i["data"] for i in chosen if i["key"].startswith("file:")]:
            if "home" in d:
                take(d["path"], "home", d["home"] + "/" + d["short"])
                folders(d["path"], homes[d["home"]], "home", d["home"] + "/")
            else:
                take(d["path"], "apt" if d["apt"] else "system", d["path"][1:])
                folders(d["path"], "", "apt" if d["apt"] else "system", "")
                system_paths.append(d["path"])
        debs = []
        for d in pick("file", "packages"):
            if d["file"]:
                shutil.copy2(d["file"], tree + "/debs/")
                debs.append(os.path.basename(d["file"]))
            else:
                missing.append(d["name"] + ": its .deb file is gone")
        remotes = []
        for d in pick("remote"):
            has_key = os.path.exists(d["gpg"])
            if has_key:
                shutil.copy2(d["gpg"], f"{tree}/keys/{d['remote']}.gpg")
            remotes.append(f"{d['remote']} {d['url']}" + (" --no-gpg-verify" if d["unsigned"] else ""))
        # One file of settings and one of settings to put back to normal, for each account
        for name in {d["dconf"] for d in pick("dconf")}:
            by_folder, resets = {}, []
            for d in pick("dconf"):
                if d["dconf"] == name and d["value"] is None:
                    resets.append(f"/{d['folder'].strip('/')}/{d['key']}".replace("//", "/"))
                elif d["dconf"] == name:
                    by_folder.setdefault(d["folder"], []).append(f"{d['key']}={d['value']}")
            for ending, text in ((".ini", "\n".join(f"[{f}]\n" + "\n".join(lines) + "\n" for f, lines in by_folder.items())), (".reset", "\n".join(resets) + "\n")):
                if text.strip():
                    with open(f"{tree}/desktop/{name}{ending}", "w") as f:
                        f.write(text)
        for kind, lines in rights.items():
            with open(f"{tree}/files/{kind}.rights", "w", errors="surrogateescape") as f:
                f.write("".join(sorted(x + "\n" for x in lines)))

        # ---- the lists at the top of the script
        def array(name, values, about):
            body = "".join(f"\n    {shlex.quote(v)}" for v in values)
            return f"# {about}\n{name}=({body}{chr(10) if values else ''})\n"
        commands = sorted(pick("command"), key=lambda d: d["time"])
        lists = "\n".join([
            f"RECORDED_ON={shlex.quote(run('sh', '-c', '. /etc/os-release; echo $PRETTY_NAME').strip())}\nRECORDED_USER={shlex.quote(main_user())}\n",
            array("ARCHS", [d["arch"] for d in pick("arch")], "Other processor types that packages may be for"),
            array("ANSWERS", [d["answer"] for d in pick("answer")], "Answers to questions that packages ask: package, question, type, answer"),
            array("PACKAGES", [d["name"] for d in pick("name", "packages") if "file" not in d], "Packages to install"),
            array("DEBS", debs, "The .deb files in the folder debs, to install"),
            array("HOLDS", [d["hold"] for d in pick("hold")], "Packages to hold at their version"),
            array("REMOVE", [d["name"] for d in pick("name", "removed")], "Packages to remove"),
            array("SNAPS", [f"{d['snap']} --channel={d['channel'] or 'latest/stable'}{' --' + d['mode'] if d['mode'] else ''}" for d in pick("snap", "snaps")], "Snaps to install"),
            array("SNAPS_HOLD", [d["snaphold"] for d in pick("snaphold")], "Snaps that don't update by themselves"),
            array("SNAPS_REMOVE", [d["snap"] for d in pick("snap", "removed")], "Snaps to remove"),
            array("FLATPAK_REMOTES", remotes, "Where Flatpaks come from: name, address, and --no-gpg-verify for one without signatures. The keys are in the folder keys"),
            array("FLATPAKS", [f"{d['origin']} {d['flatpak']}" for d in pick("flatpak")], "Flatpaks to install: source, name"),
            f"# Name of the computer, and time zone. Empty means: leave it\nHOSTNAME_NEW={shlex.quote((pick('hostname') or [{'hostname': ''}])[0]['hostname'])}\n"
            f"TIMEZONE={shlex.quote((pick('timezone') or [{'timezone': ''}])[0]['timezone'])}\n",
            array("ALTERNATIVES", [f"{d['alternative']} {d['path']}" for d in pick("alternative")], "Default programs: name, path"),
            array("FSTAB", [d["fstab"] for d in pick("fstab")], "Lines for /etc/fstab. A line whose drive isn't there is left out"),
            array("CRYPTTAB", [d["crypttab"] for d in pick("crypttab")], "Lines for /etc/crypttab. The same goes for these"),
            array("GROUPS_NEW", [("system " if d["system"] else "normal ") + d["group"] for d in pick("group")], "Groups to make"),
            array("USERS_NEW", ["\t".join(("system" if d["system"] else "person", d["user"], d["home"], d["shell"], d["about"])) for d in pick("user")],
                  "Accounts to make: kind, name, home, shell, full name, with tabs between them"),
            array("MEMBERS", [f"{d['member']} {d['in']}" for d in pick("member")], "Who joins which group"),
            array("SHELLS", [f"{d['of']} {d['shell']}" for d in pick("shell") if "of" in d], "Whose shell changes"),
            array("PASSWORDS", [f"{d['of']}:{d['password']}" for d in pick("password")], "Scrambled passwords, only there when you ticked them"),
            array("DELETE", [d["gone"] for d in pick("gone")], "Files to delete"),
            array("UNITS", [f"{d['state']} {d['unit']}" for d in pick("unit")], "Services: state, name"),
            array("COMMANDS", [f"{d['of']}\t{d['folder']}\t{d['command']}" for d in commands], "Commands of yours that you ticked: account, folder, command, with tabs between them"),
        ])
        with open(tree + "/setup.sh", "w", errors="surrogateescape") as f:
            f.write(ENGINE.replace("@LISTS@", lists).replace("@DATE@", time.strftime("%d %B %Y")).replace("@VERSION@", VERSION))
        os.chmod(tree + "/setup.sh", 0o755)
        check = subprocess.run(["bash", "-n", tree + "/setup.sh"], stderr=subprocess.PIPE, text=True)
        if check.returncode:
            raise SystemExit("The script that was made has an error in it, which is a fault in Setup Recorder:\n" + check.stderr)
        pack(tree, target)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return chosen, missing


def pack(folder, target):
    """Makes the single file from the folder. Also there as a command of its own, for a folder that was unpacked and edited."""
    if not os.path.isfile(folder + "/setup.sh"):
        raise SystemExit(f"There's no setup.sh in {folder}. Give the folder that --unpack made.")
    archive = target + ".archive"
    old = os.umask(0o077)                        # it may hold private things, so nobody else gets to read it, not even while it's being written
    try:
        with tarfile.open(archive, "w:gz") as t:
            t.add(folder, arcname="my-setup")
        total = hashlib.sha256()
        with open(archive, "rb") as f:
            while chunk := f.read(1 << 20):
                total.update(chunk)
        with open(target, "wb") as out, open(archive, "rb") as f:
            stub = STUB.replace("@SUM@", total.hexdigest())
            out.write(stub.replace("@LINES@", str(stub.count("\n") + 1)).encode())
            shutil.copyfileobj(f, out)
    finally:
        os.umask(old)
        if os.path.exists(archive):
            os.remove(archive)
    os.chmod(target, 0o700)
    name = main_user()
    if target.startswith(pwd.getpwnam(name).pw_dir + "/"):
        os.chown(target, pwd.getpwnam(name).pw_uid, pwd.getpwnam(name).pw_gid)


# The first part of the finished file. It must work with "sh", so it has nothing of bash in it.
STUB = r"""#!/bin/sh
# Made by Setup Recorder. It sets a fresh Ubuntu up the way the computer was that it was recorded on.
#   sudo sh my-setup.sh              shows what it will do, and asks before it does it
#   sudo sh my-setup.sh --help       the options
#   sh my-setup.sh --unpack FOLDER   takes it apart, to read or change it. FOLDER/setup.sh has the lists at its top
# After these lines comes an archive, so don't edit this file itself. Use --unpack.
set -eu
me=$0
[ -f "$me" ] || { echo "Start it as a file: sudo sh my-setup.sh" >&2; exit 1; }
[ "$(tail -n +@LINES@ "$me" | sha256sum | cut -d' ' -f1)" = "@SUM@" ] || { echo "This file is damaged or incomplete. Copy it again." >&2; exit 1; }
if [ "${1:-}" = "--unpack" ]; then
    [ -n "${2:-}" ] || { echo "Say where to: --unpack FOLDER" >&2; exit 1; }
    mkdir -p "$2"
    tail -n +@LINES@ "$me" | tar -C "$2" --strip-components=1 -xzpf -
    echo "Unpacked into $2. Start $2/setup.sh with sudo, or make one file again with: sudo setup-recorder pack $2"
    exit 0
fi
case " $* " in *" --help "*|*" --list "*) ;; *) [ "$(id -u)" = 0 ] || { echo "It needs sudo: sudo sh $me" >&2; exit 1; } ;; esac
d=$(mktemp -d /var/tmp/my-setup.XXXXXX)
trap 'rm -rf "$d"' EXIT
trap 'exit 130' INT TERM
tail -n +@LINES@ "$me" | tar -C "$d" --strip-components=1 -xzpf -
bash "$d/setup.sh" "$@" && r=0 || r=$?
exit $r
"""

# The script that does the work on the new computer. The lists go in at the top, and everything below them is the same every time.
ENGINE = r"""#!/bin/bash
# Your setup, recorded on @DATE@ with Setup Recorder @VERSION@.
# The lists come first. You can change them: delete a line to leave something out, or add one. The part that does the work is below them.
# It can be run again at any time. What is there already is left as it is, and files are saved before they are replaced.

@LISTS@
# ------------------------------------------------------------------------------------------------------------------------
# From here on nothing depends on what was recorded.

set -u
umask 022
here=$(cd "$(dirname "$0")" && pwd)
export LC_ALL=C.UTF-8 DEBIAN_FRONTEND=noninteractive
log=/var/log/my-setup.log
backup=/var/backups/my-setup/$(date +%Y-%m-%d_%H-%M-%S)
yes= dry= user= only= skip=
problems=()

# The parts, in the order they have to be done: sources before packages, packages before the files that change their settings,
# accounts before the files that belong to them, and your own commands when everything else is there.
parts=(system sources packages remove snaps accounts files home desktop services commands)
declare -A title=([system]="Name of the computer, time zone, drives" [sources]="Package sources and their keys" [packages]="Packages" [remove]="Remove programs"
    [snaps]="Snaps and Flatpaks" [accounts]="Accounts and groups" [files]="Files of the system" [home]="Files in home folders" [desktop]="Desktop settings"
    [services]="Services" [commands]="Your own commands")
declare -A on

usage() {
    cat <<'END'
sudo sh my-setup.sh [options]
  --list            show everything it would do, and change nothing
  --yes             don't ask
  --user NAME       the account that gets the recorded person's files and desktop settings (normally the one who calls sudo)
  --only a,b        only these parts        --skip a,b     all but these parts
                    system sources packages remove snaps accounts files home desktop services commands
  --unpack FOLDER   take it apart, to read or change it
END
}
while [ $# -gt 0 ]; do
    case $1 in
        --yes) yes=1 ;; --list) dry=1 ;; --help) usage; exit 0 ;;
        --user) user=${2:-}; shift ;; --only) only=${2:-}; shift ;; --skip) skip=${2:-}; shift ;;
        *) echo "Unknown option: $1" >&2; usage >&2; exit 1 ;;
    esac
    shift || true
done
for p in ${only//,/ } ${skip//,/ }; do [ -n "${title[$p]:-}" ] || { echo "There's no part called $p." >&2; exit 1; }; done
[ -z "$user" ] || id "$user" > /dev/null 2>&1 || { echo "There's no account called $user on this computer." >&2; exit 1; }

# The recorded person can have another name here. Their account is the one that called sudo, or the first one on the computer.
if [ -z "$user" ]; then
    user=${SUDO_USER:-}
    if [ -z "$user" ] || [ "$user" = root ]; then
        if id "$RECORDED_USER" > /dev/null 2>&1; then user=$RECORDED_USER
        else user=$(getent passwd | awk -F: '$3 >= 1000 && $3 < 60000 { print $1; exit }'); fi
    fi
fi
account() { if [ "$1" = "$RECORDED_USER" ] && [ -n "$user" ]; then echo "$user"; else echo "$1"; fi; }
home_of() { getent passwd "$1" | cut -d: -f6; }

count() { find "$@" ! -type d 2> /dev/null | wc -l; }
summary() {     # what a part would do, in a few words. A part whose numbers are all 0 is left out, so everything it does has to be counted here
    case $1 in
        system) echo "${HOSTNAME_NEW:+name $HOSTNAME_NEW, }${TIMEZONE:+$TIMEZONE, }${#ALTERNATIVES[@]} default programs, $((${#FSTAB[@]} + ${#CRYPTTAB[@]})) drives" ;;
        sources) echo "$(count "$here/files/apt") files${ARCHS[*]:+, also ${ARCHS[*]}}" ;;
        packages) echo "${#PACKAGES[@]} from Ubuntu and other sources, ${#DEBS[@]} from .deb files, ${#HOLDS[@]} held, ${#ANSWERS[@]} answers" ;;
        remove) echo "${#REMOVE[@]} packages, ${#SNAPS_REMOVE[@]} snaps" ;;
        snaps) echo "${#SNAPS[@]} snaps, ${#FLATPAKS[@]} Flatpaks, ${#FLATPAK_REMOTES[@]} sources, ${#SNAPS_HOLD[@]} held" ;;
        accounts) echo "${#USERS_NEW[@]} accounts, ${#GROUPS_NEW[@]} groups, ${#MEMBERS[@]} memberships, ${#SHELLS[@]} shells, ${#PASSWORDS[@]} passwords" ;;
        files) echo "$(count "$here/files/system") files, ${#DELETE[@]} to delete" ;;
        home) echo "$(count "$here/files/home") files" ;;
        desktop) echo "$(cat "$here"/desktop/*.ini 2> /dev/null | grep -c =) settings, $(cat "$here"/desktop/*.reset 2> /dev/null | grep -c /) back to normal" ;;
        services) echo "${#UNITS[@]} services" ;;
        commands) echo "${#COMMANDS[@]} commands" ;;
    esac
}
empty() { ! summary "$1" | grep -q '[1-9]' && [ "$1" != system ] || { [ "$1" = system ] && [ -z "$HOSTNAME_NEW$TIMEZONE" ] && [ $((${#ALTERNATIVES[@]} + ${#FSTAB[@]} + ${#CRYPTTAB[@]})) = 0 ]; }; }
for p in "${parts[@]}"; do
    on[$p]=1
    empty "$p" && on[$p]=
    [ -z "$only" ] || case ",$only," in *",$p,"*) ;; *) on[$p]= ;; esac
    case ",$skip," in *",$p,"*) on[$p]= ;; esac
done

if [ -n "$dry" ]; then
    show() { [ $# -lt 2 ] || { echo; echo "$1"; shift; printf '    %s\n' "$@"; }; }
    show "Name of the computer" ${HOSTNAME_NEW:+"$HOSTNAME_NEW"}; show "Time zone" ${TIMEZONE:+"$TIMEZONE"}
    show "Packages" "${PACKAGES[@]}"; show "From .deb files" "${DEBS[@]}"; show "Held" "${HOLDS[@]}"; show "Removed" "${REMOVE[@]}" "${SNAPS_REMOVE[@]}"
    show "Snaps" "${SNAPS[@]}"; show "Flatpaks" "${FLATPAKS[@]}"; show "Default programs" "${ALTERNATIVES[@]}"; show "Drives" "${FSTAB[@]}" "${CRYPTTAB[@]}"
    show "Accounts" "${USERS_NEW[@]}"; show "Groups" "${GROUPS_NEW[@]}" "${MEMBERS[@]}"; show "Services" "${UNITS[@]}"; show "Deleted" "${DELETE[@]}"
    mapfile -t files < <(cd "$here/files" && find apt system -mindepth 1 ! -type d -printf '/%P\n' | sort); show "Files of the system" "${files[@]}"
    mapfile -t files < <(cd "$here/files" && find home -mindepth 1 ! -type d -printf '~%P\n' | sort); show "Files in home folders" "${files[@]}"
    mapfile -t files < <(cat "$here"/desktop/*.ini 2> /dev/null); show "Desktop settings" "${files[@]}"
    show "Your own commands" "${COMMANDS[@]}"
    exit 0
fi
[ "$(id -u)" = 0 ] || { echo "It needs sudo." >&2; exit 1; }

# ---- the menu
now=$(. /etc/os-release; echo "$PRETTY_NAME")
while [ -z "$yes" ]; do
    echo; echo "Your setup, recorded on $RECORDED_ON. This computer has $now."
    [ "${RECORDED_ON%%.??.*}" = "${now%%.??.*}" ] || echo "WARNING: another system than the one it was recorded on. Some packages may have other names, and settings files may not fit."
    echo "Files and desktop settings of $RECORDED_USER go to: ${user:-nobody, there is no account}"; echo
    n=0
    for p in "${parts[@]}"; do n=$((n + 1)); printf '  %2d [%s] %-42s %s\n' $n "$([ -n "${on[$p]}" ] && echo x || echo ' ')" "${title[$p]}" "$(empty "$p" && echo - || summary "$p")"; done
    echo; read -rp "A number switches a part on or off. Enter starts, q quits: " answer || exit 1
    case $answer in
        "") break ;; q|Q) echo "Nothing was changed."; exit 0 ;;
        *[!0-9]*) ;;
        *) [ "$answer" -ge 1 ] && [ "$answer" -le ${#parts[@]} ] && { p=${parts[$((answer - 1))]}; [ -n "${on[$p]}" ] && on[$p]= || on[$p]=1; } ;;
    esac
done

# ---- tools for the parts
: >> "$log"; chmod 600 "$log"; echo "==== $(date)" >> "$log"
problem() { problems+=("$*"); echo "    NOT DONE: $*"; echo "NOT DONE: $*" >> "$log"; }
# Runs a command, with its output in the log. What fails is noted, and the rest goes on: one missing package must not cost you all the others.
try() { local what=$1; shift; echo "+ $*" >> "$log"; "$@" >> "$log" 2>&1 < /dev/null || { problem "$what"; return 1; }; }
apt() { apt-get -y -o DPkg::Lock::Timeout=600 -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold "$@"; }
save() { if [ -e "$1" ] || [ -L "$1" ]; then mkdir -p "$backup" && cp -a --parents -- "$1" "$backup/" 2>> "$log"; fi; }

# Copies a tree to its place. The list of rights has the owner by name, because the numbers of accounts differ between computers.
place() {       # tree, list, folder it goes to, account that gets everything, or nothing
    local tree=$1 list=$2 goal=$3 owner=$4 only=${5:-} mode who group path file
    # Folders first, from the top down. Those that exist keep their rights, so a wrong list can't lock anyone out of /etc
    while IFS=$'\t' read -r mode who group path; do
        case $path in */) ;; *) continue ;; esac
        [ -z "$only" ] || { case $path in "$only"/*) path=${path#"$only"/} ;; *) continue ;; esac; }
        file=${goal%/}/${path%/}
        [ -d "$file" ] || { mkdir -p "$file" && chmod "$mode" "$file" && chown "${owner:-$who:$group}" "$file" 2>> "$log"; }
    done < <(sort -t$'\t' -k4 "$list")
    while IFS=$'\t' read -r mode who group path; do
        case $path in */) continue ;; esac
        [ -z "$only" ] || { case $path in "$only"/*) path=${path#"$only"/} ;; *) continue ;; esac; }
        file=${goal%/}/$path
        [ -e "$tree/$path" ] || [ -L "$tree/$path" ] || continue       # taken out of the folder by hand
        [ -d "$file" ] && [ ! -L "$file" ] && { problem "$file is a folder here"; continue; }
        # A file that is the same already needs neither a copy nor a backup
        if [ ! -L "$tree/$path" ] && [ ! -L "$file" ] && cmp -s "$tree/$path" "$file"; then :
        elif [ -L "$tree/$path" ] && [ -L "$file" ] && [ "$(readlink "$tree/$path")" = "$(readlink "$file")" ]; then :; else
            save "$file"
            # Beside it and then renamed, so that a program never reads half a file
            cp -a -- "$tree/$path" "$file.my-setup-new" 2>> "$log" && mv -fT -- "$file.my-setup-new" "$file" || { rm -f -- "$file.my-setup-new"; problem "copy $file"; continue; }
        fi
        chown -h "${owner:-$who:$group}" "$file" 2>> "$log" || problem "owner $who:$group of $file doesn't exist here"
        [ "$mode" = - ] || chmod "$mode" "$file"        # after chown, which takes some rights away
    done < "$list"
}

do_system() {
    if [ -n "$HOSTNAME_NEW" ]; then
        try "name the computer $HOSTNAME_NEW" hostnamectl set-hostname "$HOSTNAME_NEW"
        # Without this line sudo waits for the network to tell it the new name
        grep -qw -- "$HOSTNAME_NEW" /etc/hosts || { save /etc/hosts; echo "127.0.1.1 $HOSTNAME_NEW" >> /etc/hosts; }
    fi
    [ -z "$TIMEZONE" ] || try "time zone $TIMEZONE" timedatectl set-timezone "$TIMEZONE"
    local line source where
    for table in FSTAB CRYPTTAB; do
        local -n lines=$table; local file=/etc/${table,,}
        for line in "${lines[@]}"; do
            touch "$file"; grep -qxF -- "$line" "$file" && continue
            if [ $table = FSTAB ]; then read -r source where _ <<< "$line"; else read -r _ source _ <<< "$line"; where=; fi
            # A line for a drive that isn't there makes the computer stop at its next start
            case $source in
                UUID=*|LABEL=*|PARTUUID=*|PARTLABEL=*) blkid -t "${source//\"/}" > /dev/null 2>&1 || { problem "$file: this computer has no drive $source"; continue; } ;;
                /dev/mapper/*) ;;
                /dev/*) [ -e "$source" ] || { problem "$file: this computer has no drive $source"; continue; } ;;
            esac
            save "$file"; [ -z "$(tail -c1 "$file")" ] || echo >> "$file"
            echo "$line" >> "$file"
            case $where in /*) mkdir -p "$where" ;; esac
        done
    done
}
do_sources() {
    place "$here/files/apt" "$here/files/apt.rights" / ""
    for a in "${ARCHS[@]}"; do try "processor type $a" dpkg --add-architecture "$a"; done
}
do_packages() {
    local names=() bad=() p
    try "refresh the list of packages (the network, or a package source, doesn't answer)" apt update
    [ ${#ANSWERS[@]} = 0 ] || printf '%s\n' "${ANSWERS[@]}" | debconf-set-selections >> "$log" 2>&1 || problem "answers for packages"
    # .deb files first: some bring the package source that others come from
    [ ${#DEBS[@]} = 0 ] || for p in "${DEBS[@]}"; do
        # Not older over newer, and nothing when it's there already
        local name=$(dpkg-deb -f "$here/debs/$p" Package) version=$(dpkg-deb -f "$here/debs/$p" Version) there
        there=$(dpkg-query -W -f '${Version}' "$name" 2> /dev/null)
        [ -n "$there" ] && dpkg --compare-versions "$there" ge "$version" && continue
        echo "    $p"; try "install $p" apt install "$here/debs/$p"
    done
    # All at once is fastest. If that fails, one by one, so that only the one with the fault is missing in the end
    for p in "${PACKAGES[@]}"; do if apt-cache show "$p" > /dev/null 2>&1; then names+=("$p"); else bad+=("$p"); fi; done
    if [ ${#bad[@]} -gt 0 ]; then
        apt update >> "$log" 2>&1
        for p in "${bad[@]}"; do if apt-cache show "$p" > /dev/null 2>&1; then names+=("$p"); else problem "install $p: no package source has it"; fi; done
    fi
    [ ${#names[@]} = 0 ] || apt install "${names[@]}" >> "$log" 2>&1 < /dev/null || for p in "${names[@]}"; do echo "    $p"; try "install $p" apt install "$p"; done
    [ ${#names[@]} = 0 ] || apt-mark manual "${names[@]}" >> "$log" 2>&1
    [ ${#HOLDS[@]} = 0 ] || try "hold packages" apt-mark hold "${HOLDS[@]}"
}
do_remove() {
    local p extra names=()
    for p in "${REMOVE[@]}"; do [ "$(dpkg-query -W -f '${db:Status-Status}' "$p" 2> /dev/null)" = installed ] && names+=("$p"); done
    if [ ${#names[@]} -gt 0 ]; then
        # Asked first what would go with them. On your computer nothing else went, so if something would here, the systems differ and nothing is removed
        extra=$(apt-get -s remove "${names[@]}" 2> /dev/null | awk '$1 == "Remv" { print $2 }' | grep -vxF "$(printf '%s\n' "${REMOVE[@]%%:*}" "${REMOVE[@]}")" | tr '\n' ' ')
        if [ -n "$extra" ]; then problem "remove ${names[*]}: that would take these along: $extra"; else try "remove ${names[*]}" apt remove "${names[@]}"; fi
    fi
    for p in "${SNAPS_REMOVE[@]}"; do ! snap list "$p" > /dev/null 2>&1 || try "remove the snap $p" snap remove "$p"; done
}
do_snaps() {
    local s name rest
    for s in "${SNAPS[@]}"; do
        read -r name rest <<< "$s"; echo "    $name"
        if snap list "$name" > /dev/null 2>&1; then try "snap $name" snap refresh "$name" ${rest%% *}; else try "snap $name" snap install "$name" $rest; fi
    done
    for s in "${SNAPS_HOLD[@]}"; do try "hold the snap $s" snap refresh --hold=forever "$s"; done
    for s in "${FLATPAK_REMOTES[@]}"; do
        local extra; read -r name rest extra <<< "$s"
        if [ -f "$here/keys/$name.gpg" ]; then try "Flatpak source $name" flatpak remote-add --system --if-not-exists --gpg-import="$here/keys/$name.gpg" "$name" "$rest"
        else try "Flatpak source $name" flatpak remote-add --system --if-not-exists $extra "$name" "$rest"; fi
    done
    for s in "${FLATPAKS[@]}"; do read -r name rest <<< "$s"; echo "    $rest"; try "Flatpak $rest" flatpak install --system --noninteractive -y "$name" "$rest"; done
}
do_accounts() {
    local kind name dir shell about row
    for row in "${GROUPS_NEW[@]}"; do
        read -r kind name <<< "$row"; getent group "$name" > /dev/null && continue
        if [ "$kind" = system ]; then try "group $name" groupadd --system "$name"; else try "group $name" groupadd "$name"; fi
    done
    for row in "${USERS_NEW[@]}"; do
        IFS=$'\t' read -r kind name dir shell about <<< "$row"; id "$name" > /dev/null 2>&1 && continue
        if [ "$kind" = system ]; then try "account $name" useradd --system --home-dir "$dir" --shell "$shell" --comment "$about" "$name"
        else try "account $name" useradd --create-home --home-dir "$dir" --shell "$shell" --comment "$about" "$name" && echo "    $name has no password yet. Set one with: sudo passwd $name"; fi
    done
    for row in "${MEMBERS[@]}"; do read -r name kind <<< "$row"; try "$name in group $kind" usermod -aG "$kind" "$(account "$name")"; done
    for row in "${SHELLS[@]}"; do read -r name shell <<< "$row"; try "shell of $name" usermod --shell "$shell" "$(account "$name")"; done
    for row in "${PASSWORDS[@]}"; do name=$(account "${row%%:*}"); printf '%s:%s\n' "$name" "${row#*:}" | chpasswd -e 2>> "$log" || problem "password of $name"; done
}
do_files() {
    local f
    place "$here/files/system" "$here/files/system.rights" / ""
    for f in "${DELETE[@]}"; do [ -d "$f" ] || { save "$f"; rm -f -- "$f"; }; done
    # What has to be told that its settings changed. Only for those that did, as some take a while
    has() { compgen -G "$here/files/system/$1" > /dev/null; }
    has "etc/systemd/*" && try "reload systemd" systemctl daemon-reload
    has "etc/udev/*" && try "reload udev" udevadm control --reload
    # It also reads settings that aren't yours and complains about those, so what it says only goes into the log. They count from the next start in any case
    has "etc/sysctl*" && sysctl --system >> "$log" 2>&1
    has "etc/locale.gen" && try "languages" locale-gen
    has "usr/local/share/ca-certificates/*" && try "certificates" update-ca-certificates
    has "etc/libvirt/*" && try "virtual machines" systemctl try-restart libvirtd virtqemud virtnetworkd virtstoraged
    if has "etc/modprobe.d/*" || has "etc/initramfs-tools/*" || has "etc/dracut.conf*" || has "etc/modules*"; then
        if command -v update-initramfs > /dev/null; then try "start files of the kernel" update-initramfs -u -k all; elif command -v dracut > /dev/null; then try "start files of the kernel" dracut --regenerate-all --force; fi
    fi
    if has "etc/default/grub*" || has "etc/grub.d/*"; then ! command -v update-grub > /dev/null || try "start menu" update-grub; fi
}
do_home() {
    local d name dir
    for d in "$here"/files/home/*/; do
        [ -d "$d" ] || continue
        d=${d%/}; name=$(account "${d##*/}"); dir=$(home_of "$name")
        [ -n "$dir" ] && [ -d "$dir" ] || { problem "files of ${d##*/}: there's no such account here"; continue; }
        place "$d" "$here/files/home.rights" "$dir" "$name:$(id -gn "$name")" "${d##*/}"
        # Some settings have the whole path in them, and it's another one here
        if [ "${d##*/}" != root ] && [ "$dir" != "/home/${d##*/}" ] && grep -rqsIF "/home/${d##*/}/" "$d"; then problem "some files of ${d##*/} name the folder /home/${d##*/}, which is $dir here"; fi
    done
}
# Desktop settings belong to a session. When the person is signed in, theirs is used, so that they see the change at once
as_session() {
    local name=$1 bus=/run/user/$(id -u "$1")/bus; shift
    if [ -S "$bus" ]; then runuser -u "$name" -- env HOME="$(home_of "$name")" XDG_RUNTIME_DIR="${bus%/bus}" DBUS_SESSION_BUS_ADDRESS="unix:path=$bus" "$@"
    else runuser -u "$name" -- env -u XDG_RUNTIME_DIR HOME="$(home_of "$name")" dbus-run-session -- "$@"; fi
}
do_desktop() {
    local f name key
    command -v dconf > /dev/null || try "install dconf" apt install dconf-cli dbus-daemon
    for f in "$here"/desktop/*.ini; do
        [ -f "$f" ] || continue
        name=$(basename "$f" .ini); name=$(account "$name")
        id "$name" > /dev/null 2>&1 || { problem "desktop settings of $name: there's no such account here"; continue; }
        as_session "$name" dconf load / < "$f" >> "$log" 2>&1 || problem "desktop settings of $name"
    done
    for f in "$here"/desktop/*.reset; do
        [ -f "$f" ] || continue
        name=$(account "$(basename "$f" .reset)")
        while read -r key; do as_session "$name" dconf reset "$key" >> "$log" 2>&1 < /dev/null || problem "put $key back to normal"; done < "$f"
    done
}
do_services() {
    local row state name
    for row in "${UNITS[@]}"; do
        read -r state name <<< "$row"
        [ "$(systemctl is-enabled "$name" 2> /dev/null)" = "$state" ] && continue
        # What isn't here needs no switching off
        [ "$state" != disabled ] || systemctl cat "$name" > /dev/null 2>&1 || continue
        # "--now" also starts or stops it. The network and the desktop are left for the next start, because this may run through them
        local now=--now; case $name in *etwork*|gdm*|display-manager*|ssh*|systemd-*) now= ;; esac
        case $state in enabled) try "switch on $name" systemctl enable $now "$name" ;; disabled) try "switch off $name" systemctl disable $now "$name" ;;
            masked) try "block $name" systemctl mask $now "$name" ;; esac
    done
}
do_commands() {
    local row who dir command rest home
    for row in "${COMMANDS[@]}"; do
        # Not with read, because a command can have several lines
        who=${row%%$'\t'*}; rest=${row#*$'\t'}; dir=${rest%%$'\t'*}; command=${rest#*$'\t'}
        home=$(home_of "$(account "$who")")
        [ "$who" = root ] || dir=${dir/#\/home\/$who/$home}
        [ -d "$dir" ] || dir=$home
        echo "    $who: $command"; echo "+ ($who, $dir) $command" >> "$log"
        # With the terminal, because a command may ask something. "sudo" in it works, since root is asked for no password
        if [ "$who" = root ]; then (cd "$dir" && HOME=/root bash -c "$command"); else (cd "$dir" && runuser -u "$(account "$who")" -- env HOME="$home" bash -c "$command"); fi 2>&1 | tee -a "$log"
        [ "${PIPESTATUS[0]}" = 0 ] || problem "command: $command"
    done
}

# Default programs come after the packages that bring them
finish_alternatives() { local row name path; for row in "${ALTERNATIVES[@]}"; do read -r name path <<< "$row"; try "default program $name" update-alternatives --set "$name" "$path"; done; }

for p in "${parts[@]}"; do
    [ -n "${on[$p]}" ] || continue
    echo "${title[$p]} ..."; "do_$p"
    [ "$p" != packages ] || finish_alternatives
done
[ -n "${on[packages]}" ] || [ -z "${on[system]}" ] || finish_alternatives

echo
if [ ${#problems[@]} = 0 ]; then echo "Everything is done."; else echo "Done, except for these (${#problems[@]}):"; printf '  - %s\n' "${problems[@]}"; echo "The reasons are in $log."; fi
[ ! -d "$backup" ] || echo "Files that were replaced are in $backup."
echo "Restart the computer, so that everything takes effect."
[ ${#problems[@]} = 0 ]
"""


# ---------------------------------------------------------------- the menu

def with_choices(items):
    """Puts the user's own choices over the suggestions"""
    choices = load_json(CHOICES, {})
    for i in items:
        i["on"] = choices.get(i["key"], i["on"])
    return items


def differences():
    base = load_json(BASE, None)
    if base is None:
        raise SystemExit("Nothing was recorded yet. Start with: sudo setup-recorder start")
    print("Comparing with the start ...", flush=True)
    return with_choices(compare(base, look()))


def box(items):
    n = sum(i["on"] for i in items)
    return "[x]" if n == len(items) else "[ ]" if n == 0 else "[~]"


def ask(text):
    try:
        return input(text).strip()
    except EOFError:
        return "q"


def toggle(items):
    """Ticks all of them, or unticks all when all are ticked. Ticking a secret gets a plain warning, and is then done."""
    value = not all(i["on"] for i in items)
    if value and any(i["part"] == "secrets" for i in items):
        print("\nWARNING: this puts a password or a key into the script. Anyone who gets the file has it.")
        if ask("Put it in? (y/n) ").lower() != "y":
            return
    for i in items:
        i["on"] = value
    choices = load_json(CHOICES, {})
    choices.update({i["key"]: value for i in items})
    save_json(CHOICES, choices)


def browse(title, rows, below=None):
    """One screen of the review. rows: [(name, items)]. below(name, items) opens the next one."""
    page, size = 0, max(10, shutil.get_terminal_size().lines - 9)
    while True:
        print(f"\n{title}")
        for n, (name, its) in list(enumerate(rows, 1))[page * size:(page + 1) * size]:
            total, notes = sum(i["size"] for i in its), {i["note"] for i in its if i["note"]}
            extra = ", ".join(([f"{sum(i['on'] for i in its)} of {len(its)}"] if below else []) + ([size_text(total)] if total > 1 << 20 else []) + (sorted(notes) if len(notes) == 1 and all(i["note"] for i in its) else []))
            print(f" {n:3} {box(its)} {name}" + (f"   ({extra})" if extra else ""))
        more = f", m: more ({page + 1} of {(len(rows) - 1) // size + 1})" if len(rows) > size else ""
        answer = ask("Number: tick or untick" + (", o and a number: open" if below else "") + more + ", Enter: back > ").lower()
        if answer in ("", "q", "b"):
            return
        if answer == "m":
            page = (page + 1) % ((len(rows) - 1) // size + 1)
        m = re.fullmatch(r"(o?)\s*(\d+)", answer)
        if m and 1 <= int(m[2]) <= len(rows):
            name, its = rows[int(m[2]) - 1]
            if m[1] and below:
                below(name, its)
            else:
                toggle(its)


def review(items):
    names = dict(PARTS)

    def groups(its):
        out = {}
        for i in its:
            out.setdefault(i["group"], []).append(i)
        return sorted(out.items(), key=lambda g: not g[0].startswith("Look at"))      # what needs a look comes first
    single = lambda name, its: browse(name, [(i["name"], [i]) for i in its])
    part = lambda name, its: browse(name, groups(its), single)
    browse("What you did. Ticked things go into the script.", [(names[p], [i for i in items if i["part"] == p]) for p, _ in PARTS if any(i["part"] == p for i in items)], part)


def overview(items):
    """In a few lines: what goes in, and above all what doesn't"""
    print("\nWhat you did since the start:")
    for part, name in PARTS:
        its = [i for i in items if i["part"] == part]
        if its:
            print(f"  {box(its)} {name}: {sum(i['on'] for i in its)} of {len(its)}")
    look_at = [i for i in items if not i["on"] and i["group"].startswith("Look at these")]
    if look_at:
        print(f"\n{plural(len(look_at), 'command')} may have done something that can't be seen by comparing. Look under Commands you typed:")
        for i in look_at[:8]:
            print("    " + i["name"])
    for text, its in ((f"without its .deb file", [i for i in items if i["key"].startswith("deb:") and not i["data"]["file"]]),
                      ("left out because of its size", [i for i in items if i["note"] == "very big" and not i["on"]])):
        for i in its:
            print(f"  NOT IN IT: {i['name']}, {text}")
    # These are the only guesses that can lose something, so they are named and not only counted
    guessed = [i for i in items if i["part"] == "files" and not i["on"] and i["group"].startswith("Made while") and i["name"].startswith(("/etc/", "/usr/local/"))]
    if guessed:
        print(f"\n{plural(len(guessed), 'file')} changed while programs were being installed, and so probably by them. If one was you, tick it under Files of the system:")
        for i in guessed[:8]:
            print("    " + i["name"])
        if len(guessed) > 8:
            print(f"    and {len(guessed) - 8} more")
    print("\nDisks of virtual machines, and anything on other drives, are never in it.")


def make(items, target=None):
    name = main_user()
    target = os.path.abspath(target or f"{pwd.getpwnam(name).pw_dir}/my-setup-{socket.gethostname()}-{time.strftime('%Y-%m-%d_%H-%M')}.sh")
    if os.path.isdir(target):
        target += "/my-setup.sh"
    print("Writing the script ...", flush=True)
    chosen, missing = build(items, target)
    print(f"\n{target}   ({size_text(os.path.getsize(target))}, {plural(len(chosen), 'thing')})")
    for m in missing:
        print("  NOT IN IT: " + m)
    secrets = sum(i["part"] == "secrets" for i in chosen)
    print(f"WARNING: it holds {plural(secrets, 'password or key')}, because you ticked them. Keep it to yourself." if secrets else
          "Passwords and keys that were recognized are not in it. Look through it before you give it to others.")
    print(f"Copy it to a USB stick before you wipe anything. On the new computer:  sudo sh {os.path.basename(target)}")
    return target


def installer_answers():
    """Ubuntu's installer writes down what was chosen in it, in the form that it can read again"""
    source = "/var/log/installer/autoinstall-user-data"
    if not os.path.exists(source):
        print("\nUbuntu's installer left no answers on this computer.")
        return
    name = main_user()
    target = pwd.getpwnam(name).pw_dir + "/autoinstall.yaml"
    if os.path.exists(target) and ask(f"\n{target} exists. Replace it? (y/n) ").lower() != "y":
        return
    shutil.copyfile(source, target)
    os.chmod(target, 0o600)
    os.chown(target, pwd.getpwnam(name).pw_uid, pwd.getpwnam(name).pw_gid)
    print(f"""
{target}
These are your answers to Ubuntu's installer. It can take them again, under "Automated installation" in the installer.
WARNING: it can hold your scrambled password, and it says which drive to use. An installation with it ERASES that drive, and may not ask first.
Read it before you use it, above all on a computer with several drives.""")


def menu():
    while True:
        base = load_json(BASE, None)
        print(f"\nSetup Recorder {VERSION}")
        if base:
            when = time.strftime("%d %B %Y %H:%M", time.localtime(base["time"]))
            print(("Recording since " if recording() else "Stopped. The recording began on ") + when + ".")
        else:
            print("Nothing is being recorded.")
        print("""
  1  Start recording now                 on a fresh install, before you change anything
  2  Start late                          you began without it: works out the start from Ubuntu's logs
  3  See what was recorded, and choose   every program, file and setting can be ticked or unticked
  4  Make the script                     recording goes on
  5  Make the script and stop recording
  6  Stop recording without a script     what was recorded stays
  7  Save your answers to Ubuntu's installer
  q  Quit""")
        answer = ask("> ").lower()
        if answer in ("1", "2"):
            if base and ask("WARNING: this forgets the recording that is there. Begin again? (y/n) ").lower() != "y":
                continue
            start(late=answer == "2")
            return
        if answer in ("3", "4", "5"):
            if not base:
                print("Nothing was recorded yet. Choose 1 first.")
                continue
            items = differences()
            if answer == "3":
                review(items)
            overview(items)
            if answer != "3":
                make(items)
            if answer == "5":
                remove_hooks()
                print("Recording has stopped.")
        elif answer == "6":
            remove_hooks()
            print("Recording has stopped. 3 and 4 still work.")
        elif answer == "7":
            installer_answers()
        elif answer in ("q", ""):
            return


def main():
    p = argparse.ArgumentParser(prog="setup-recorder", description="Records how you set up a fresh Ubuntu, and makes a script that does it again.",
                                epilog="Without a command it shows the menu.")
    sub = p.add_subparsers(dest="do")
    s = sub.add_parser("start", help="start recording")
    s.add_argument("--late", action="store_true", help="work out the start from Ubuntu's logs")
    s.add_argument("--again", action="store_true", help="forget the recording that is there")
    sub.add_parser("show", help="list what was recorded, with [x] for what goes into the script").add_argument("--all", action="store_true", help="every single thing")
    sub.add_parser("make", help="make the script").add_argument("file", nargs="?")
    sub.add_parser("stop", help="stop recording; what was recorded stays")
    sub.add_parser("answers", help="save your answers to Ubuntu's installer")
    k = sub.add_parser("pack", help="make one file from an unpacked folder")
    k.add_argument("folder")
    k.add_argument("file", nargs="?", default="my-setup.sh")
    a = p.parse_args()
    os.umask(0o022)         # files that root runs later, such as apt's hook, must not be writable by others, whatever the terminal was set to
    if os.geteuid() != 0:
        raise SystemExit("It needs sudo, to see all settings: sudo python3 " + sys.argv[0])
    if a.do == "start":
        if os.path.exists(BASE) and not a.again:
            raise SystemExit("There is a recording already. --again forgets it and begins anew.")
        start(a.late)
    elif a.do == "show":
        items = differences()
        overview(items)
        if a.all:
            for i in items:
                print(f"[{'x' if i['on'] else ' '}] {i['part']} | {i['group']} | {i['name']}" + (f"  ({i['note']})" if i["note"] else ""))
    elif a.do == "make":
        items = differences()
        overview(items)
        make(items, a.file)
    elif a.do == "stop":
        remove_hooks()
        print("Recording has stopped. What was recorded stays, and \"setup-recorder make\" still works.")
    elif a.do == "answers":
        installer_answers()
    elif a.do == "pack":
        pack(os.path.abspath(a.folder).rstrip("/"), os.path.abspath(a.file))
        print(os.path.abspath(a.file))
    else:
        menu()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nStopped.")
        sys.exit(130)
