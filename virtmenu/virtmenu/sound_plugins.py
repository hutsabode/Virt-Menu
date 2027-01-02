"""The effects that this computer has for the sound graph: those inside PipeWire itself, and LADSPA and LV2 plugins from other packages.

It comes from Patchwire's plugins.py. A LADSPA plugin is a piece of a program that has to be opened to learn what it can do. That happens in a process of its own,
so a broken plugin can't take virtual-virtman down. LV2 plugins describe themselves in text files, which are only read.
"""
import ctypes
import glob
import json
import math
import os
import re
import subprocess
import sys
from pathlib import Path

LADSPA_DIRS = [p for p in os.environ.get("LADSPA_PATH", "").split(":") if p] + [
    str(Path.home() / ".ladspa"), "/usr/lib/ladspa", "/usr/local/lib/ladspa", "/usr/lib64/ladspa", *glob.glob("/usr/lib/*-linux-gnu/ladspa")]
LV2_DIRS = [p for p in os.environ.get("LV2_PATH", "").split(":") if p] + [
    str(Path.home() / ".lv2"), "/usr/lib/lv2", "/usr/local/lib/lv2", "/usr/lib64/lv2", *glob.glob("/usr/lib/*-linux-gnu/lv2")]
VERSION = 1                                     # of what is remembered below. A higher number makes every computer look again

FILTERS = {"bq_lowpass": "Low-pass filter: only what is below", "bq_highpass": "High-pass filter: only what is above", "bq_bandpass": "Band-pass filter: only what is around",
           "bq_notch": "Notch filter: all but what is around", "bq_peaking": "Equalizer band", "bq_lowshelf": "Bass", "bq_highshelf": "Treble", "bq_allpass": "All-pass filter: turns the phase"}


def builtin_plugins():
    """What PipeWire can do without any further package. Their controls have the names that PipeWire gives them."""
    def one(label, name, controls, **more):
        return {"kind": "builtin", "id": label, "label": label, "name": name, "ins": 1, "outs": 1, "controls": [
            {"name": n, "min": float(low), "max": float(high), "default": float(at)} for n, low, high, at in controls], **more}
    return [
        *(one(k, name, [("Freq", 10, 20000, 100 if k == "bq_lowshelf" else 6000 if k == "bq_highshelf" else 1000), ("Q", 0.1, 10, 0.7), *([("Gain", -24, 24, 0)] if k in ("bq_peaking", "bq_lowshelf", "bq_highshelf") else [])])
          for k, name in FILTERS.items()),
        one("delay", "Echo", [("Delay (s)", 0, 2, 0.25), ("Feedback", 0, 0.95, 0.4), ("Feedforward", 0, 1, 0.5)], config={"max-delay": 2.1}),
        one("noisegate", "Noise gate: silence below a level", [("Open Threshold", 0, 0.5, 0.04), ("Close Threshold", 0, 0.5, 0.03), ("Attack (s)", 0, 1, 0.005), ("Hold (s)", 0, 2, 0.05), ("Release (s)", 0, 2, 0.01)]),
        one("dcblock", "DC blocker: takes out a constant offset", [("R", 0.9, 1, 0.995)])]


# ------------------------------------------------------------------ LADSPA

class _Hint(ctypes.Structure):
    _fields_ = [("hint", ctypes.c_int), ("lower", ctypes.c_float), ("upper", ctypes.c_float)]


class _Desc(ctypes.Structure):
    _fields_ = [("UniqueID", ctypes.c_ulong), ("Label", ctypes.c_char_p), ("Properties", ctypes.c_int),
                ("Name", ctypes.c_char_p), ("Maker", ctypes.c_char_p), ("Copyright", ctypes.c_char_p),
                ("PortCount", ctypes.c_ulong), ("PortDescriptors", ctypes.POINTER(ctypes.c_int)),
                ("PortNames", ctypes.POINTER(ctypes.c_char_p)), ("PortRangeHints", ctypes.POINTER(_Hint))]


def _ladspa_default(h, lo, hi):
    """LADSPA_HINT_DEFAULT_* -> value."""
    d = h & 0x3C0
    log = h & 0x10
    def mix(a):
        if log and lo > 0 and hi > 0:
            return math.exp(math.log(lo) * (1 - a) + math.log(hi) * a)
        return lo * (1 - a) + hi * a
    return {0x40: lo, 0x80: mix(0.25), 0xC0: mix(0.5), 0x100: mix(0.75), 0x140: hi,
            0x200: 0.0, 0x240: 1.0, 0x280: 100.0, 0x2C0: 440.0}.get(d, lo if h & 0x1 else 0.0)


def _scan_ladspa_file(path):
    """All effects in one file. Those without a way in and a way out, such as tone generators, can't stand on a cable."""
    lib = ctypes.CDLL(path)
    fn = lib.ladspa_descriptor
    fn.restype = ctypes.POINTER(_Desc)
    fn.argtypes = [ctypes.c_ulong]
    out = []
    i = 0
    while True:
        dp = fn(i)
        if not dp:
            break
        d = dp.contents
        ins = outs = 0
        controls = []
        for p in range(d.PortCount):
            pd = d.PortDescriptors[p]
            name = d.PortNames[p].decode(errors="replace")
            is_in, is_out, is_ctl, is_audio = pd & 1, pd & 2, pd & 4, pd & 8
            if is_audio:
                ins += bool(is_in)
                outs += bool(is_out)
            elif is_ctl and is_in:
                h = d.PortRangeHints[p]
                lo = h.lower if h.hint & 0x1 else 0.0
                hi = h.upper if h.hint & 0x2 else max(1.0, lo + 1.0)
                if h.hint & 0x8:     # sample rate relative
                    lo, hi = lo * 48000, hi * 48000
                if h.hint & 0x4:     # toggled
                    lo, hi = 0.0, 1.0
                controls.append({"name": name, "min": float(lo), "max": float(hi),
                                 "default": float(_ladspa_default(h.hint, lo, hi)),
                                 "toggle": bool(h.hint & 0x4), "integer": bool(h.hint & 0x20)})
        if ins and outs:
            out.append({"kind": "ladspa", "id": f"{path}:{d.Label.decode()}", "plugin": path,
                        "label": d.Label.decode(), "name": d.Name.decode(errors="replace"),
                        "maker": (d.Maker or b"").decode(errors="replace"),
                        "ins": ins, "outs": outs, "controls": controls})
        i += 1
    return out


def scan_ladspa():
    """All LADSPA effects. They are opened in a process of its own. When a plugin brings that down, another one goes on behind it."""
    seen, files, out = set(), [], []
    for d in LADSPA_DIRS:
        for f in sorted(glob.glob(os.path.join(d, "*.so"))):
            if os.path.realpath(f) not in seen:
                seen.add(os.path.realpath(f))
                files.append(f)
    while files:
        try:
            got = subprocess.run([sys.executable, "-I", "-c", "import sys; sys.path.insert(0, sys.argv.pop(1)); from virtmenu.sound_plugins import child; child(sys.argv[1:])",
                                  str(Path(__file__).resolve().parent.parent), *files], capture_output=True, text=True, errors="replace", timeout=60, stdin=subprocess.DEVNULL, check=False).stdout
        except (OSError, subprocess.TimeoutExpired):
            break
        done = 0
        for line in got.splitlines():           # one line for each file. A plugin may print something, too
            try:
                found = json.loads(line)
            except ValueError:
                continue
            if isinstance(found, list):
                out.extend(found)
                done += 1
        files = files[done + 1:]                # the one after the last answer is what brought it down
    return out


def child(files):
    """What that process does: one line for each file."""
    for f in files:
        try:
            found = _scan_ladspa_file(f)
        except Exception:  # noqa: BLE001, whatever is wrong with one plugin, the others are still wanted
            found = []
        print(json.dumps(found), flush=True)


# ------------------------------------------------------------------ LV2

LV2 = "http://lv2plug.in/ns/lv2core#"
_TOK = re.compile(r'<[^>]*>|"""(?:.|\n)*?"""|"(?:[^"\\]|\\.)*"|(?<![\w])([A-Za-z][\w-]*)?:([\w-][\w.-]*[\w-]|[\w-])?')


def _expand(text):
    """Turtle prefixed names -> <full URIs> (strings and IRIs untouched)."""
    prefixes = {p: u for p, u in re.findall(r"@prefix\s+([\w-]*):\s*<([^>]*)>", text)}
    body = re.sub(r"@prefix[^\n]*\n", "\n", text)

    def sub(m):
        if m.group(0)[0] in '<"':
            return m.group(0)
        pre = m.group(1) or ""
        if pre in prefixes:
            return f"<{prefixes[pre]}{m.group(2) or ''}>"
        return m.group(0)
    return _TOK.sub(sub, body)


def _blocks(text):
    """Every [...] group (any depth)."""
    out, stack = [], []
    instr = False
    for i, ch in enumerate(text):
        if ch == '"':
            instr = not instr
        if instr:
            continue
        if ch == "[":
            stack.append(i)
        elif ch == "]" and stack:
            out.append(text[stack.pop() + 1:i])
    return out


def _num(block, key):
    m = re.search(rf"<{re.escape(LV2 + key)}>\s+([-+]?[0-9.]+(?:[eE][+-]?\d+)?)", block)
    try:
        return float(m.group(1)) if m else None
    except ValueError:
        return None


def _parse_lv2_ttl(text):
    """The number of ways in and out, and the controls, from one plugin's description."""
    ins = outs = 0
    controls = []
    for block in _blocks(text):
        if f"<{LV2}symbol>" not in block:
            continue
        is_in = f"<{LV2}InputPort>" in block
        is_out = f"<{LV2}OutputPort>" in block
        if f"<{LV2}AudioPort>" in block:
            ins += is_in
            outs += is_out
        elif f"<{LV2}ControlPort>" in block and is_in:
            sym = re.search(rf'<{re.escape(LV2)}symbol>\s+"([^"]+)"', block)
            name = re.search(rf'<{re.escape(LV2)}name>\s+"([^"]+)"', block)
            lo, hi, de = _num(block, "minimum"), _num(block, "maximum"), _num(block, "default")
            lo = 0.0 if lo is None else lo
            hi = max(lo + 1.0, 1.0) if hi is None else hi
            controls.append({"name": sym.group(1), "title": name.group(1) if name else sym.group(1),
                             "min": lo, "max": hi, "default": lo if de is None else de,
                             "toggle": f"<{LV2}toggled>" in block})
    return ins, outs, controls


def scan_lv2():
    """All LV2 effects, from their text files."""
    out, seen = [], set()
    for d in LV2_DIRS:
        for manifest in sorted(glob.glob(os.path.join(d, "*.lv2", "manifest.ttl"))):
            bundle = os.path.dirname(manifest)
            try:
                man = _expand(Path(manifest).read_text(errors="replace"))
            except OSError:
                continue
            uris = re.findall(rf"<([^>]+)>\s+a\s+[^.;]*<{re.escape(LV2)}Plugin>", man)
            if not uris:
                continue
            texts = {}
            for ttl in glob.glob(os.path.join(bundle, "*.ttl")):
                try:
                    texts[ttl] = _expand(Path(ttl).read_text(errors="replace"))
                except OSError:
                    pass
            for uri in uris:
                if uri in seen:
                    continue
                seen.add(uri)
                # the plugin's own description: from "<uri>" to the next top-level subject
                body = ""
                for t in texts.values():
                    i = t.find(f"<{uri}>")
                    while i >= 0:
                        j = len(t)
                        for m in re.finditer(r"\n<[^>]+>\s+(?:a|<)", t[i + 1:]):
                            j = i + 1 + m.start()
                            break
                        body += t[i:j]
                        i = t.find(f"<{uri}>", j)
                name = re.search(r'<http://usefulinc.com/ns/doap#name>\s+"([^"]+)"', body)
                ins, outs, controls = _parse_lv2_ttl(body)
                if ins and outs:
                    out.append({"kind": "lv2", "id": uri, "plugin": uri,
                                "name": name.group(1) if name else uri.rsplit("/", 1)[-1],
                                "ins": ins, "outs": outs, "controls": controls})
    return out


def places():
    """What tells whether plugins were added or removed: the folders and when they changed."""
    out = [VERSION]
    for d in dict.fromkeys(LADSPA_DIRS + LV2_DIRS):
        try:
            out.append([d, int(os.stat(d).st_mtime)])
        except OSError:
            pass
    return out


def lv2_works():
    """Whether this PipeWire can run LV2 plugins. Ubuntu's can't."""
    return any(glob.glob(p) for p in ("/usr/lib/*/spa-0.2/filter-graph/*-lv2.so", "/usr/lib64/spa-0.2/filter-graph/*-lv2.so", "/usr/lib/spa-0.2/filter-graph/*-lv2.so",
                                      "/usr/lib/*/pipewire-0.3/filter-chain/*-lv2.so", "/usr/lib64/pipewire-0.3/filter-chain/*-lv2.so"))


def scan(again=False):
    """All effects, those inside PipeWire first. It is remembered until the folders change, because opening hundreds of plugins takes a while."""
    path = os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"), "virtmenu", "sound-plugins.json")
    now, found = places(), None
    if not again:
        try:
            with open(path, encoding="utf-8") as f:
                old = json.load(f)
            found = old["found"] if old["places"] == now else None
        except (OSError, ValueError, KeyError, TypeError):
            pass
    if found is None:
        found = sorted(scan_ladspa() + scan_lv2(), key=lambda p: p["name"].lower())
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path + ".new", "w", encoding="utf-8") as f:
                json.dump({"places": now, "found": found}, f)
            os.replace(path + ".new", path)
        except OSError:
            pass                                # it is only looked for again the next time
    return builtin_plugins() + found
