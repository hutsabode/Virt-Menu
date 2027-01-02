"""What the person can add to the sound graph: virtual speakers and microphones, loops, equalizers, cleaned microphones, effects on cables, and recordings.

It does what Patchwire's effects.py, plugins.py and recorder.py do. Each added thing is an entry in the rules, {"name": …, "type": …, "label": …, …}, and runs as a
small PipeWire program of its own that sound_keeper.py starts, so it is there after every sign-in, also without a window. Its box in the graph has the key that
sound_graph.made_key() gives, and that key stays the same whatever the person changes, so the cables stay, too.

A recording is no rule. It is a program that takes sound and says in its properties what it records, see record_command(). The keeper plugs it in, and again whenever
a VM or program that was silent starts to play. Everything about it can be read from PipeWire, so it goes on without a window, and any window can stop it.
"""
import json
import os
import re
import secrets
import time

from .sound_graph import MADE, MIDI, RECORD, clean

BANDS = (31, 63, 125, 250, 500, 1000, 2000, 4000, 8000, 16000)      # of the equalizer, in Hz
TYPES = {"speakers": "Virtual speakers", "mic": "Virtual microphone", "loop": "Loop", "eq": "Equalizer", "clean": "Cleaned microphone", "plugin": "Effect"}
FORMATS = {".flac": "FLAC, smaller without any loss", ".wav": "WAV, which every program can open", ".ogg": "Ogg, much smaller with a slight loss"}
SPA = {"FL", "FR", "FC", "LFE", "RL", "RR", "SL", "SR", "MONO", "RC", "FLC", "FRC", "TFL", "TFR", "TRL", "TRR"}        # names of channels that PipeWire knows
LAYOUTS = {1: "MONO", 2: "FL FR", 3: "FL FR LFE", 4: "FL FR RL RR", 5: "FL FR FC RL RR", 6: "FL FR FC LFE RL RR", 8: "FL FR FC LFE RL RR SL SR"}
START = """context.properties = { log.level = 1 }
context.spa-libs = { audio.convert.* = audioconvert/libspa-audioconvert support.* = support/libspa-support }
context.modules = [
  { name = libpipewire-module-rt flags = [ ifexists nofail ] }
  { name = libpipewire-module-protocol-native }
  { name = libpipewire-module-client-node }
  { name = libpipewire-module-adapter }
"""
OLD_NAME = "Virt Menu"                          # what this program and its folder for recordings were called until version 1.100


def quoted(text):
    """A text for PipeWire's settings files, which use the rules of JSON for what is in quotation marks."""
    return json.dumps(clean(text), ensure_ascii=False)


def new_name(kind):
    """The name of a new thing in PipeWire. It has only letters that are safe in a path, and never changes, unlike what the person calls it."""
    return f"{MADE}{kind}-{secrets.token_hex(3)}"


def positions(count):
    return LAYOUTS.get(count) or " ".join(f"AUX{i}" for i in range(count))


def known(entries):
    """The entries that can be used. A rules file that somebody changed by hand must not stop the others, and a name is part of a path."""
    return [e for e in entries if isinstance(e, dict) and e.get("type") in TYPES and re.fullmatch(re.escape(MADE) + r"[a-z]+-[0-9a-f]{6}", str(e.get("name")))]


# ------------------------------------------------------------- the programs

def text(entry):
    """The settings of the small program behind an entry, see command()."""
    name, label, kind = entry["name"], quoted(entry.get("label") or TYPES[entry["type"]]), entry["type"]
    count = min(max(int(entry.get("channels", 2)), 1), 32)
    said = f'node.description = {label} media.name = {label}'
    if kind in ("speakers", "mic"):
        group = "Audio/Sink" if kind == "speakers" else "Audio/Source/Virtual"
        # monitor.channel-volumes: what others hear of these speakers follows their volume, as with a real mixer
        return f'{{ factory.name = support.null-audio-sink node.name = "{name}" {said} media.class = {group} audio.position = [ {positions(count)} ] monitor.channel-volumes = true }}'
    into, out = target(entry.get("from"), True), target(entry.get("to"), False)
    if kind == "loop":
        return START + f"""  {{ name = libpipewire-module-loopback args = {{ {said} audio.position = [ {positions(count)} ]
      target.delay.sec = {min(max(int(entry.get("delay", 0)), 0), 5000) / 1000}
      capture.props = {{ node.name = "{name}" {said} {into} }}
      playback.props = {{ node.name = "{name}.out" {said} {out} }} }} }}
]
"""
    if kind == "clean" and not (noise := rnnoise()):
        # The echo canceller that comes with PipeWire also takes out noise. What it would compare with, the sound of the speakers, stays empty
        return START + f"""  {{ name = libpipewire-module-echo-cancel args = {{ library.name = aec/libspa-aec-webrtc audio.channels = 1 audio.position = [ MONO ] monitor.mode = false
      aec.args = {{ webrtc.noise_suppression = true webrtc.high_pass_filter = true webrtc.gain_control = false webrtc.extended_filter = false webrtc.delay_agnostic = true }}
      capture.props = {{ node.name = "{name}.in" {said} node.passive = true {into} }}
      source.props = {{ node.name = "{name}" {said} }}
      sink.props = {{ node.name = "{name}.ref" {said} node.passive = true priority.session = 0 priority.driver = 0 }}
      playback.props = {{ node.name = "{name}.ref.out" {said} node.passive = true node.autoconnect = false }} }} }}
]
"""
    if kind == "clean":
        nodes = f'{{ type = ladspa name = fx plugin = {quoted(noise)} label = noise_suppressor_mono control = {{ "VAD Threshold (%)" = {value(entry, "VAD Threshold (%)", 50.0)} }} }}'
        return chain(name, said, nodes, "", "MONO", "MONO", f'node.name = "{name}.in" node.passive = true {into}', f'node.name = "{name}" media.class = Audio/Source')
    if kind == "eq":
        nodes, links = [], []
        for i, hz in enumerate(BANDS):
            way = "bq_lowshelf" if i == 0 else "bq_highshelf" if i == len(BANDS) - 1 else "bq_peaking"
            nodes.append(f'{{ type = builtin name = b{i} label = {way} control = {{ "Freq" = {float(hz)} "Q" = 1.0 "Gain" = {value(entry, f"b{i}:Gain", 0.0)} }} }}')
            links += [f'{{ output = "b{i - 1}:Out" input = "b{i}:In" }}'] if i else []
        return chain(name, said, " ".join(nodes), " ".join(links), positions(count), positions(count), f'node.name = "{name}" media.class = Audio/Sink', f'node.name = "{name}.out" {out}')
    p = entry["plugin"]
    which = {"builtin": f'label = {quoted(p.get("label", ""))}', "ladspa": f'plugin = {quoted(p.get("plugin", ""))} label = {quoted(p.get("label", ""))}', "lv2": f'plugin = {quoted(p.get("plugin", ""))}'}[p["kind"]]
    if p.get("config"):
        which += " config = { " + " ".join(f"{quoted(k)} = {float(v)}" for k, v in p["config"].items()) + " }"
    values = " ".join(f'{quoted(c["name"])} = {value(entry, c["name"], c["default"])}' for c in p["controls"])
    # The person connects both ends, so WirePlumber connects nothing
    return chain(name, said, f'{{ type = {p["kind"]} name = fx {which} control = {{ {values} }} }}', "", " ".join(entry["ins"]), " ".join(entry["outs"]),
                 f'node.name = "{name}" media.class = Stream/Input/Audio node.autoconnect = false node.passive = true', f'node.name = "{name}.out" node.autoconnect = false')


def command(entry, path):
    """The program behind an entry. path: the file with its text()."""
    if entry["type"] in ("speakers", "mic"):    # a device that PipeWire itself makes. It exists for as long as this program stays connected
        return ["pw-cli", "--monitor", "create-node", "adapter", text(entry)]
    return ["pipewire", "-c", path]


def chain(name, said, nodes, links, ins, outs, capture, playback):
    """The settings of a filter chain. ins and outs: the names of the channels on both sides. With more channels than an effect has, PipeWire runs it several times."""
    return START + f"""  {{ name = libpipewire-module-filter-chain args = {{ {said}
      filter.graph = {{ nodes = [ {nodes} ] {f"links = [ {links} ]" if links else ""} }}
      capture.props = {{ {capture} {said} audio.channels = {len(ins.split())} audio.position = [ {ins} ] }}
      playback.props = {{ {playback} {said} audio.channels = {len(outs.split())} audio.position = [ {outs} ] }} }} }}
]
"""


def target(key, listens):
    """Where a stream of ours belongs at first. key: that of a device in the graph, "" for the usual one, or "-" for nothing until the person connects it. Speakers are listened to through the copy of what they play."""
    if not key:
        return ""
    if key == "-":
        return "node.autoconnect = false"
    name = key.partition(":")[2]
    return f"target.object = {quoted(name.removesuffix('.monitor'))}" + (" stream.capture.sink = true" if listens and name.endswith(".monitor") else "")


def value(entry, control, otherwise):
    """What the person set a control to."""
    try:
        return float(entry.get("values", {}).get(control, otherwise))
    except (TypeError, ValueError):
        return float(otherwise)


def rnnoise():
    """The plugin for noise suppression that was trained with recordings of people, when it is installed. "" without."""
    from .sound_plugins import LADSPA_DIRS
    return next((p for d in LADSPA_DIRS for n in ("librnnoise_ladspa.so", "rnnoise_ladspa.so") if os.path.exists(p := os.path.join(d, n))), "")


def shape(entry):
    """What an entry's program depends on. Moving a control changes the running program and starts no new one, or every move would make a gap."""
    return text({k: v for k, v in entry.items() if k != "values"})


def controls(entry):
    """The controls of an entry: [{"name": as PipeWire calls it, "title": …, "min": …, "max": …, "default": …, "toggle": …, "integer": …}]."""
    if entry["type"] == "eq":
        return [{"name": f"b{i}:Gain", "title": f"{hz} Hz" if hz < 1000 else f"{hz // 1000} kHz", "min": -24.0, "max": 24.0, "default": 0.0, "unit": "dB"} for i, hz in enumerate(BANDS)]
    if entry["type"] == "clean" and rnnoise():
        return [{"name": "VAD Threshold (%)", "title": "Silence what is less likely to be a voice than", "min": 0.0, "max": 99.0, "default": 50.0, "unit": "%"}]
    return [{"title": c["name"], **c} for c in entry["plugin"]["controls"]] if entry["type"] == "plugin" else []


def set_command(entry, node, control, number):
    """The command that moves a control of the running program. node: the number of its first stream."""
    return ["pw-cli", "set-param", str(node), "Props", f'{{ params = [ {quoted(control if entry["type"] == "eq" else "fx:" + control)} {float(number)} ] }}']


def fitting(plugin, pairs):
    """The channels of an effect for a cable with these pairs of channels: (those that it takes, those that it gives)."""
    for i in (1, 0):                            # the names of where the sound goes fit best, because one microphone may go to two ears
        names = [p[i] for p in pairs]
        if len(set(names)) == len(names) and set(names) <= SPA:
            break
    else:
        names = [f"AUX{i}" for i in range(len(pairs))]
    times = max(1, -(-len(names) // max(plugin["ins"], plugin["outs"])))
    return tuple(names if n * times == len(names) else positions(n * times).split() for n in (plugin["ins"], plugin["outs"]))


# --------------------------------------------------------------- recordings

def folder():
    """Where recordings go if the person doesn't say anything else."""
    music = os.path.expanduser("~/Music")
    try:
        with open(os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "user-dirs.dirs"), encoding="utf-8") as f:
            found = re.search(r'^XDG_MUSIC_DIR="(.+)"', f.read(), re.MULTILINE)
        music = found[1].replace("$HOME", os.path.expanduser("~")) if found else music
    except OSError:
        pass
    old = os.path.join(music, OLD_NAME)
    return old if os.path.isdir(old) else os.path.join(music, "virtual-virtman")       # all recordings of one person stay together


def file_name(label, ending):
    """A name that says what was recorded and when."""
    safe = "".join(c if c.isalnum() or c in "-_ ()" else "_" for c in clean(label)).strip()[:80]
    return f"{safe or 'Recording'} {time.strftime('%Y-%m-%d %H-%M-%S')}{ending}"


def record_command(box, path, notes=False):
    """The program that records a box into a file, for as long as it runs. notes: its MIDI instead of its sound.

    It never connects by itself. Its properties tell the keeper which box it wants, and which channel each of its ports is for."""
    channels = [c for c in box.outs if c.startswith(MIDI) == notes] or ["FL", "FR"]        # a VM that is silent so far
    count = 1 if notes else len(channels)
    fits = not notes and set(channels) <= SPA
    more = {"node.name": f"{RECORD}{secrets.token_hex(3)}", "node.description": f"Recording {clean(box.label)}", "application.name": "virtual-virtman recorder", "node.autoconnect": False,
            "node.always-process": True, "node.want-driver": True,         # so that silence in between is recorded as silence and not left out
            "virtmenu.from": box.key, "virtmenu.channels": json.dumps(channels), "virtmenu.file": path, "virtmenu.since": str(int(time.time()))}
    return ["pw-record", "--target", "0", "-P", json.dumps(more, ensure_ascii=False),
            *(["--midi"] if notes else ["--rate", "48000", "--channels", str(count), "--format", "vorbis" if path.endswith(".ogg") else "s24",
                                                      *(["--channel-map", ",".join(channels)] if fits else [])]), path]


def length(seconds):
    """12 s, 3:05 or 1:02:03."""
    seconds = max(int(seconds), 0)
    return f"{seconds} s" if seconds < 60 else f"{seconds // 60}:{seconds % 60:02}" if seconds < 3600 else f"{seconds // 3600}:{seconds // 60 % 60:02}:{seconds % 60:02}"
