"""Watches the logs for known problems and says what to do about them. Fixed patterns, no AI, nothing leaves this computer."""
import json
import os
import re
import subprocess
import time

from . import debug, gpu

# problems.json belongs to the compendium. problems_more.json has what goes wrong around it: memory, networks, files.
FILES = [os.path.join(os.path.dirname(__file__), f) for f in ("problems.json", "problems_more.json")]
QUIET = ("iommu-on", "ivrs-ioapic")             # seen on computers where everything works
UNITS = ("_TRANSPORT=kernel", "+", "_SYSTEMD_UNIT=libvirtd.service", "+", "_SYSTEMD_UNIT=virtqemud.service")
_known = None


def known():
    """The known problems with their patterns, read once. They are in files of their own, so that a problem can be added without touching the
    program."""
    global _known
    if _known is None:
        _known = []
        for file in FILES:
            with open(file, encoding="utf-8") as f:
                _known += [dict(p, re=re.compile(p["pattern"], re.I)) for p in json.load(f)["problems"]]
    return _known


def for_here(p):
    """A computer that is a VM itself has no BIOS setup to change."""
    if p["id"] not in ("no-iommu", "no-kvm") or not gpu.in_vm():
        return p
    return dict(p, why=gpu.NO_IOMMU if p["id"] == "no-iommu" else gpu.NO_SVM, fixes=[dict(text="Look at what this VM has and lacks.", go="gpu-status")])


def match(text, log=None):
    """The known problems in a text: [dict(problem, line=…, addr=…)], each problem once per device."""
    out, seen = [], set()
    for line in text.splitlines():
        for p in known():
            if log and log not in p["log"]:
                continue
            m = p["re"].search(line)
            if not m:
                continue
            addr = m.groupdict().get("addr") or ""
            if (p["id"], addr) not in seen:
                seen.add((p["id"], addr))
                out.append(dict(for_here(p), line=line.strip()[:400], addr=addr))
            break                               # one line is one problem, the first pattern in the file wins
    return out


def fixes_text(text):
    """What to add below an error message, or ''."""
    out = []
    for p in match(text)[:2]:
        out.append(f"{p['title']}. {p['why']}\n" + "\n".join(f"{i}. {x['text']}" for i, x in enumerate(p["fixes"], 1)))
    return "\n\n".join(out)


class Watcher:
    """Reads what the kernel and libvirt wrote since the last look."""

    def __init__(self):
        self.since, self.cursor, self.can = time.time(), "", True

    def look(self):
        """New (log, line) pairs. Ubuntu lets the computer's owner read the journal without a password."""
        cmd = ["journalctl", "-q", "-o", "json", "--no-pager", "-n", "2000", "--output-fields=MESSAGE,_TRANSPORT",
               *([f"--after-cursor={self.cursor}"] if self.cursor else [f"--since=@{int(self.since)}"]), *UNITS]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=20, stdin=subprocess.DEVNULL)
        except (OSError, subprocess.TimeoutExpired):
            self.can = False
            return []
        self.can = r.returncode == 0 and "not seeing messages" not in r.stderr
        out = []
        for line in r.stdout.splitlines():
            try:
                e = json.loads(line)
            except ValueError:
                continue
            self.cursor = e.get("__CURSOR", self.cursor)
            if isinstance(e.get("MESSAGE"), str):
                out.append(("kernel" if e.get("_TRANSPORT") == "kernel" else "libvirt", e["MESSAGE"]))
        return out

    def problems(self):
        """New problems, and the lines around them for the AI to look at."""
        lines = self.look()
        found = [p for log in ("kernel", "libvirt") for p in match("\n".join(t for k, t in lines if k == log), log)]
        return found, [t for _k, t in lines if re.search(r"(?i)error|fail|warn|denied|refus|timeout|reset|vfio|iommu|AER", t)][-30:]


def for_ai(text):
    """The part of a log that the model gets: without names and addresses, and short."""
    lines = [x.strip()[:300] for x in debug.clean(text, debug.names()).splitlines() if x.strip()]
    bad = [x for x in lines if re.search(r"(?i)error|fail|denied|refus|not |cannot|timeout|invalid|unable", x)]
    return "\n".join((bad or lines)[-15:])
