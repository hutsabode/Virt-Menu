"""Red Hat's virtio drivers for Windows VMs, as Fedora publishes them. Runs as root.

Each release is kept in its own folder, so an older one stays available. The download comes from Fedora over an
encrypted connection. Whether a driver is genuine and unchanged is finally decided by Windows, which refuses to
install one whose signature does not fit.
"""
import glob
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import urllib.request

from . import own_files
from .gpu import GpuError, P, log

SITE = "https://fedorapeople.org/groups/virt/virtio-win/direct-downloads/stable-virtio/"
ARCHIVE = "https://fedorapeople.org/groups/virt/virtio-win/direct-downloads/archive-virtio/"
SEEN = "/etc/virtmenu/drivers.json"      # what was found in and put into each VM
VERSION_RE = re.compile(r"0\.1\.\d{2,4}$")
DISC = "/var/lib/virtmenu/virtmenu-drivers.iso"          # from the package virtmenu-drivers: Fedora's disc and our helper in one
PACKAGE = "virtmenu-drivers"
OLDEST = "0.1.240"                       # the first ones after it that carry w11 folders and Microsoft's signature
FOLDER = "/var/lib/virtmenu/drivers"
WINDOWS = ("w11", "w10")
CATALOGS = {"viostor.cat": "viostor", "vioscsi.cat": "vioscsi", "netkvm.cat": "NetKVM", "balloon.cat": "Balloon",
            "viomem.cat": "viomem", "vioser.cat": "vioserial", "viorng.cat": "viorng", "vioinput.cat": "vioinput",
            "pvpanic.cat": "pvpanic", "viofs.cat": "viofs", "viogpudo.cat": "viogpudo"}
WHAT = {"viostor": "disks", "vioscsi": "SCSI disks", "NetKVM": "network", "Balloon": "memory balloon", "viomem": "memory",
        "vioserial": "guest agent channel", "viorng": "random numbers", "vioinput": "keyboard and mouse", "pvpanic": "crash notice",
        "viofs": "shared folders", "viogpudo": "display"}
STORAGE = ("viostor", "vioscsi")
# Storage, network, memory, agent channel, random numbers, input, crash notice, shared folders, display and board devices.
NAMES = ("viostor", "vioscsi", "NetKVM", "Balloon", "viomem", "vioserial", "viorng", "vioinput", "pvpanic", "viofs", "viogpudo",
         "qemufwcfg", "qemupciserial")
SIGNER = b"Microsoft Windows Hardware Compatibility Publisher"


def key(version):
    return [int(x) for x in re.findall(r"\d+", version)]


def disc():
    """The driver disc for VMs, or '' when its package is not installed."""
    return DISC if os.path.isfile(P(DISC)) else ""


def on_disc():
    """The release on that disc, or ''."""
    try:
        with open(P(DISC.replace(".iso", ".version")), encoding="ascii") as f:
            version = f.read().strip()
    except OSError:
        return ""
    return version if disc() and VERSION_RE.match(version) else ""


def installed():
    """Versions that are on this computer, newest first."""
    found = [os.path.basename(p) for p in glob.glob(P(FOLDER) + "/*") if os.path.isdir(p + "/w11/NetKVM")]
    return sorted(found, key=key, reverse=True)


def _open(url):
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "virtmenu"}), timeout=60)


def _page(url, plain=False):
    """The text of one of Fedora's download pages. plain: when nobody answers, raise the OSError as it is, for a caller that has its own way to say it."""
    try:
        with _open(url) as r:
            return r.read(1 << 20).decode("utf-8", "replace")
    except OSError as e:
        if plain:
            raise
        raise GpuError(f"Fedora's download site does not answer: {e}") from e


def latest():
    """(version, address) of Fedora's newest stable release."""
    page = _page(SITE)
    names = re.findall(r'href="(virtio-win-([\d.]+)\.iso)"', page)
    if not names:
        raise GpuError("Fedora's download page looks different than expected. Nothing was downloaded.")
    name, version = max(names, key=lambda x: key(x[1]))
    return version, SITE + name


def releases():
    """Versions that Fedora offers, newest first."""
    page = _page(ARCHIVE)
    found = {m for m in re.findall(r'href="virtio-win-(0\.1\.\d+)-\d+/"', page) if key(m) > key(OLDEST)}
    return sorted(found, key=key, reverse=True)


def address(version):
    """Where Fedora keeps one release."""
    page = _page(ARCHIVE, plain=True)
    builds = re.findall(rf'href="(virtio-win-{re.escape(version)}-(\d+)/)"', page)
    if not builds:
        raise GpuError(f"Fedora does not offer version {version}.")
    return ARCHIVE + max(builds, key=lambda b: int(b[1]))[0] + f"virtio-win-{version}.iso"


def release_of(driver_version):
    """100.103.104.30200 belongs to release 0.1.302."""
    n = key(driver_version)
    return f"0.1.{n[-1] // 100}" if len(n) == 4 and n[-1] >= 1000 else ""


def about_inf(data):
    """(our name for the driver, its release) from the text of an .inf file, or None when it is not one of these."""
    text = data.decode("utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "latin-1", "replace")
    cat = re.search(r"^\s*CatalogFile\s*=\s*([\w.-]+)", text, re.M | re.I)
    ver = re.search(r"^\s*DriverVer\s*=\s*[\d/]+\s*,\s*([\d.]+)", text, re.M | re.I)
    name = cat and CATALOGS.get(cat[1].lower())
    return (name, release_of(ver[1])) if name and ver and release_of(ver[1]) else None


def newest_of(found):
    """{name: newest release} from [(name, release)]."""
    out = {}
    for name, release in found:
        if name not in out or key(release) > key(out[name]):
            out[name] = release
    return out


def main_release(have):
    """The release to name for a VM. Its disk drivers may be newer after going back."""
    return max([r for n, r in have.items() if n not in STORAGE] or have.values(), key=key, default="")


def seen():
    """What the last look into each VM's disk found, or {} before the first one. Looking takes a while and needs root, so the lists show what was
    seen."""
    return own_files.read_json(P(SEEN), {})


def remember(uuid, **what):
    from .gpu import write
    all_ = seen()
    all_.setdefault(uuid, {}).update(what, time=time.strftime("%Y-%m-%d %H:%M"))
    write(SEEN, json.dumps(all_, indent=1) + "\n", 0o644)


def get(wanted=""):
    """Make a release ready if it is not yet, and return its version. The one on the driver disc needs no download, and is used when none is named."""
    if wanted and not VERSION_RE.match(wanted):
        raise GpuError("That is not a driver version.")
    if wanted in installed():
        return wanted
    own = on_disc()
    if own and wanted in ("", own):
        if own not in installed():
            os.makedirs(P(FOLDER), exist_ok=True)
            work = tempfile.mkdtemp(prefix=".new-", dir=P(FOLDER))
            try:
                unpack(P(DISC), work + "/ready")
                os.chmod(work + "/ready", 0o755)
                os.rename(work + "/ready", P(f"{FOLDER}/{own}"))
            finally:
                shutil.rmtree(work, ignore_errors=True)
        log(f"Fedora's virtio drivers, version {own}, are ready.")
        return own
    try:
        version, url = (wanted, address(wanted)) if wanted else latest()
    except GpuError as e:
        have = installed()
        if wanted or not have:
            raise
        log(f"{e} Using version {have[0]}, which is already here.")
        return have[0]
    except OSError as e:
        raise GpuError(f"Fedora's download site does not answer: {e}") from e
    if version in installed():
        log(f"Fedora's newest virtio drivers, version {version}, are already here.")
        return version
    os.makedirs(P(FOLDER), exist_ok=True)
    work = tempfile.mkdtemp(prefix=".new-", dir=P(FOLDER))
    try:
        disc = work + "/disc.iso"
        with _open(url) as r, open(disc, "wb") as f:
            total, done, said = int(r.headers.get("Content-Length") or 0), 0, 0.0
            if total and shutil.disk_usage(work).free < total * 1.3:
                raise GpuError(f"The download needs {total * 1.3 / 1e9:.1f} GB of free space on the system disk.")
            log(f"Downloading Fedora's virtio drivers, version {version} ({total >> 20} MB).")
            while chunk := r.read(1 << 20):
                f.write(chunk)
                done += len(chunk)
                if time.monotonic() - said > 5:
                    said = time.monotonic()
                    print(f"  {done >> 20} of {total >> 20} MB", flush=True)
            if total and done != total:
                raise GpuError("The download stopped too early. Try again.")
        unpack(disc, work + "/ready")
        os.chmod(work + "/ready", 0o755)
        os.rename(work + "/ready", P(f"{FOLDER}/{version}"))
    except OSError as e:
        raise GpuError(f"The download failed: {e}") from e
    finally:
        shutil.rmtree(work, ignore_errors=True)
    log(f"Version {version} is ready. Older versions are kept.")
    return version


def unpack(disc, to):
    """Take the 64-bit drivers out of the disc, sorted as w11/NAME/files."""
    os.makedirs(to)
    raw = to + "/raw"
    os.makedirs(raw)
    r = subprocess.run(["bsdtar", "-x", "-f", disc, "-C", raw, "--no-same-owner", "--no-same-permissions", "--exclude", "*.pdb",
                        "--exclude", "*.msi", "--exclude", "virtio-win-guest-tools.exe"], capture_output=True, text=True)
    # The disc holds equal files once, with links between folders, so all of it is unpacked. Go by what must be there.
    listed = subprocess.run(["bsdtar", "-t", "-f", disc], capture_output=True, text=True).stdout.splitlines()
    ours = [x for x in listed if re.match(rf"({'|'.join(NAMES)})/({'|'.join(WINDOWS)})/amd64/[^/]+\.\w+$", x) and not x.endswith(".pdb")]
    missing = [x for x in ours if not os.path.isfile(f"{raw}/{x}")]
    if not ours or missing:
        raise GpuError("The downloaded disc could not be read. " + " ".join(missing[:3]) + r.stderr.strip()[-200:])
    for w in WINDOWS:
        for n in NAMES:
            src = f"{raw}/{n}/{w}/amd64"
            cats = glob.glob(src + "/*.cat")
            if not glob.glob(src + "/*.inf") or not cats:
                continue
            if not all(signed(c) for c in cats):
                raise GpuError(f"The {n} driver in the download is not signed by Microsoft, so none of it is used.")
            os.makedirs(f"{to}/{w}", exist_ok=True)
            shutil.move(src, f"{to}/{w}/{n}")
    if not os.path.isdir(f"{to}/w11/NetKVM"):
        raise GpuError("The downloaded disc does not hold the expected drivers.")
    if os.path.exists(raw + "/virtio-win_license.txt"):
        shutil.move(raw + "/virtio-win_license.txt", to + "/LICENSE.txt")
    shutil.rmtree(raw)
    for folder, _dirs, files in os.walk(to):
        os.chmod(folder, 0o755)
        for f in files:
            os.chmod(os.path.join(folder, f), 0o644)


def signed(cat):
    """Is Microsoft's hardware signature on this driver, and does it fit the file?"""
    r = subprocess.run(["openssl", "smime", "-verify", "-noverify", "-inform", "der", "-in", cat, "-out", "/dev/null"],
                       capture_output=True)
    certs = subprocess.run(["openssl", "pkcs7", "-inform", "der", "-in", cat, "-print_certs", "-noout"], capture_output=True)
    return r.returncode == 0 and SIGNER in certs.stdout


def files(version, windows, skip=()):
    """{name in the VM: file here} for one release and one Windows, without the drivers in skip."""
    base = f"{FOLDER}/{version}/{windows}"
    return {"drivers/" + os.path.relpath(p, P(base)): base + "/" + os.path.relpath(p, P(base))
            for p in glob.glob(P(base) + "/*/*")
            if os.path.isfile(p) and os.path.basename(os.path.dirname(p)) not in skip}
