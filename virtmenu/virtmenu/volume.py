"""The volume of a VM or of another computer, for the slider below its screen. No GTK here. The slider itself is in volume_pages.py.

There are two places where a volume can be set, and both are needed:

- HERE: what comes out of this computer. That is a stream in PipeWire, the same one that is a box in the sound graph, and the same number that the mixer there shows. So the slider and the mixer always agree, because
  neither keeps a number of its own: both read PipeWire. A VM plays here when its sound goes to PipeWire or through SPICE. Another computer plays here only when it shares its sound, see patchwire.py.
- THERE: the volume of the system in that VM or on that computer, which its own speakers go by. MeshCentral carries no sound, so for most of its computers this is the only one. It is also the one for a VM with a graphics
  card of its own, whose sound goes straight to a monitor.

The scripts for THERE are wrapped and read by session.py, as all others that run on other computers."""
import base64
import json
import os
import secrets
from dataclasses import dataclass

from . import listen, session, sound_graph
from .core import HostError

HERE, THERE = "here", "there"
LOUDEST = sound_graph.LOUDEST                   # 150 %, as in the mixer
WAIT = 25                                       # seconds for an answer from there


@dataclass
class Level:
    """How loud something is. volume: 1.0 is 100 %, as people see it in their desktop."""
    volume: float
    muted: bool = False


# ------------------------------------------------ here

def _streams(world, objects, pid):
    """The nodes that this program plays through, in the order in which they came. All of a program's SPICE connections share one client there, so only the order tells them apart, see displays.sounds()."""
    clients = {o["id"]: o for o in objects if o.get("type", "").endswith(":Client")}
    out = []
    for o in objects:
        p = listen.props(o)
        who = clients.get(p.get("client.id"))
        if o.get("type", "").endswith(":Node") and o["id"] in world.facts and p.get("media.class") == "Stream/Output/Audio" and who and str(listen.props(who).get("application.process.id") or p.get("application.process.id")) == str(pid):
            out.append((int(p.get("object.serial") or o["id"]), o["id"]))
    return [n for _serial, n in sorted(out)]


def playing_here(objects, vm="", names=(), spice=None, pid=0, this=False, vm_of=listen.owner):
    """{number of a node in PipeWire: Level} of what plays on this computer for a VM or another computer.

    objects: listen.objects(). vm: the VM's name in libvirt. names: what the other computer is called, in small letters. spice: (which one of our SPICE connections that play now it is, how many there are), or None.
    pid: a program that plays its sound, or 0. this: this computer itself, which is the device that it usually plays on."""
    world = sound_graph.read_world(objects, vm_of)
    nodes, cables = [], world.cables()
    for key, box in world.boxes.items():
        if vm and key == "vm:" + sound_graph.clean(vm):
            nodes += box.streams("out")
        # It plays through this computer's speakers, because the person there or here pointed it that way
        elif key.startswith("app:" + sound_graph.LENT) and key[len("app:" + sound_graph.LENT):].casefold() in names:
            nodes += box.streams("out")
        # Or this computer fetches what it plays. Without a cable, nothing of that is heard
        elif box.kind == "far" and box.monitor and box.pc_name.casefold() in names and any(a == key for a, _b in cables):
            nodes += [n for n, kind in box.nodes.items() if kind.startswith("Audio/Source")]
        elif this and key == world.default.get("out"):
            nodes += [n for n, kind in box.nodes.items() if kind.startswith("Audio/")]
    if pid:
        nodes += _streams(world, objects, pid)
    if spice:
        ours = _streams(world, objects, os.getpid())
        if len(ours) == spice[1]:               # a stream may come or go just now. Then nobody can say which is which, and a wrong guess would turn down another VM
            nodes.append(ours[spice[0]])
    return {n: Level(world.facts[n]["volume"], world.facts[n]["muted"]) for n in nodes if n in world.facts}


def set_here(nodes, volume=None, muted=None):
    """Set these nodes. It takes effect at once, and the mixer shows it."""
    for n in nodes:
        if volume is not None:
            listen.pw("wpctl", "set-volume", str(n), f"{min(max(volume, 0), LOUDEST):.3f}")
        if muted is not None:
            listen.pw("wpctl", "set-mute", str(n), str(int(muted)))


# ------------------------------------------------ there

# The sound belongs to the person who is signed in at the screen, and not to root, as whom this usually runs. The one whose session is active comes first. Without a session at a screen, whoever has a sound system
# running is taken, such as somebody who is signed in over the network. {volume} and {mute} are numbers, or empty to leave them alone.
LINUX = r"""
v={volume}; m={mute}; who=; id=
for s in $(loginctl list-sessions --no-legend | awk '{print $1}'); do
    [ "$(loginctl show-session "$s" -p Class --value)" = user ] && [ -n "$(loginctl show-session "$s" -p Seat --value)" ] || continue
    on=$(loginctl show-session "$s" -p Active --value)
    if [ -z "$who" ] || [ "$on" = yes ]; then who=$(loginctl show-session "$s" -p Name --value); fi
    [ "$on" = yes ] && break
done
if [ -n "$who" ]; then id=$(id -u "$who"); else
    for d in /run/user/*; do
        if [ -S "$d/pipewire-0" ] || [ -S "$d/pulse/native" ]; then id=${d##*/}; who=$(id -nu "$id"); [ "$id" -ge 1000 ] && break; fi
    done
fi
as() {
    if [ "$(id -u)" = "$id" ]; then timeout 8 env XDG_RUNTIME_DIR=/run/user/$id "$@"
    else timeout 8 runuser -u "$who" -- env XDG_RUNTIME_DIR=/run/user/$id DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/$id/bus "$@"; fi
}
if [ -z "$id" ]; then say no nobody
elif [ "$(id -u)" != 0 ] && [ "$(id -u)" != "$id" ]; then say no rights
elif has wpctl && as wpctl get-volume @DEFAULT_AUDIO_SINK@ | grep -q Volume; then
    [ -n "$v" ] && as wpctl set-volume @DEFAULT_AUDIO_SINK@ "$v"
    [ -n "$m" ] && as wpctl set-mute @DEFAULT_AUDIO_SINK@ "$m"
    x=$(as wpctl get-volume @DEFAULT_AUDIO_SINK@)
    say volume "$(echo "$x" | awk '{print $2}')" "$(echo "$x" | grep -c MUTED)"
elif has pactl && as pactl get-sink-volume @DEFAULT_SINK@ | grep -q %; then
    [ -n "$v" ] && as pactl set-sink-volume @DEFAULT_SINK@ "$(awk "BEGIN {printf \"%d\", $v*100+.5}")%"
    [ -n "$m" ] && as pactl set-sink-mute @DEFAULT_SINK@ "$m"
    say volume "$(as pactl get-sink-volume @DEFAULT_SINK@ | grep -o '[0-9]*%' | head -n 1 | awk '{print $1/100}')" "$(as pactl get-sink-mute @DEFAULT_SINK@ | grep -c yes)"
elif has wpctl || has pactl; then say no output
else say no program
fi
"""

# Windows has no command for the volume, so its own programming interface is called, IAudioEndpointVolume. Its functions are found by their place in the list, so all of them have to stand here in Microsoft's order,
# also those that nothing uses. 0 and 1 in GetDefaultAudioEndpoint: what plays, and for everything but telephony.
WINDOWS = r"""
Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
namespace VV {
[ComImport, Guid("5CDF2C82-841E-4546-9722-0CF74078229A"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
public interface IVolume {
    [PreserveSig] int RegisterControlChangeNotify(IntPtr n);
    [PreserveSig] int UnregisterControlChangeNotify(IntPtr n);
    [PreserveSig] int GetChannelCount(out uint n);
    [PreserveSig] int SetMasterVolumeLevel(float v, IntPtr why);
    [PreserveSig] int SetMasterVolumeLevelScalar(float v, IntPtr why);
    [PreserveSig] int GetMasterVolumeLevel(out float v);
    [PreserveSig] int GetMasterVolumeLevelScalar(out float v);
    [PreserveSig] int SetChannelVolumeLevel(uint c, float v, IntPtr why);
    [PreserveSig] int SetChannelVolumeLevelScalar(uint c, float v, IntPtr why);
    [PreserveSig] int GetChannelVolumeLevel(uint c, out float v);
    [PreserveSig] int GetChannelVolumeLevelScalar(uint c, out float v);
    [PreserveSig] int SetMute(int on, IntPtr why);
    [PreserveSig] int GetMute(out int on);
}
[ComImport, Guid("D666063F-1587-4E43-81F1-B948E807363F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
public interface IDevice {
    [PreserveSig] int Activate(ref Guid what, uint how, IntPtr with, [MarshalAs(UnmanagedType.IUnknown)] out object got);
}
[ComImport, Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
public interface IDevices {
    [PreserveSig] int EnumAudioEndpoints(int flow, uint state, out IntPtr all);
    [PreserveSig] int GetDefaultAudioEndpoint(int flow, int role, out IDevice got);
}
[ComImport, Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")]
public class Devices { }
public static class Sound {
    public static IVolume Open() {
        IDevice d;
        if (((IDevices)(object)new Devices()).GetDefaultAudioEndpoint(0, 1, out d) != 0 || d == null) return null;
        Guid g = typeof(IVolume).GUID;
        object o;
        Marshal.ThrowExceptionForHR(d.Activate(ref g, 23, IntPtr.Zero, out o));
        return (IVolume)o;
    }
    public static void Set(IVolume v, float level) { Marshal.ThrowExceptionForHR(v.SetMasterVolumeLevelScalar(level, IntPtr.Zero)); }
    public static void Mute(IVolume v, int on) { Marshal.ThrowExceptionForHR(v.SetMute(on, IntPtr.Zero)); }
    public static float Level(IVolume v) { float x; Marshal.ThrowExceptionForHR(v.GetMasterVolumeLevelScalar(out x)); return x; }
    public static int Muted(IVolume v) { int x; Marshal.ThrowExceptionForHR(v.GetMute(out x)); return x; }
}
}
'@
$v='{volume}'; $m='{mute}'
try {
    $e=[VV.Sound]::Open()
    if ($null -eq $e) { S 'no' 'output' } else {
        if ($v) { [VV.Sound]::Set($e, [Math]::Min(1, [single]::Parse($v, [Globalization.CultureInfo]::InvariantCulture))) }
        if ($m) { [VV.Sound]::Mute($e, [int]$m) }
        S 'volume' ([string]::Format([Globalization.CultureInfo]::InvariantCulture, '{0:0.000}', [VV.Sound]::Level($e))) ([VV.Sound]::Muted($e))
    }
} catch { S 'no' $_.Exception.Message }
"""
WHY = {"nobody": "Nobody is signed in there, and only then does it have a volume.", "output": "It has no sound output now, or its sound system does not run.",
       "rights": "The account that virtual-virtman uses there may not touch the sound of the person who is signed in.",
       "program": "Neither wpctl nor pactl is installed there, and one of them is needed to set its volume."}


def script(win, volume=None, muted=None):
    """What runs there. Without a volume or muted, it only looks."""
    text = WINDOWS if win else LINUX
    return text.replace("{volume}", "" if volume is None else f"{min(max(volume, 0), LOUDEST):.3f}").replace("{mute}", "" if muted is None else str(int(muted)))


def read(lines):
    """The Level in the answer. Raises HostError with the reason when there is none."""
    for word, *rest in lines:
        if word == "volume" and len(rest) > 1:
            return Level(session.number(rest[0]), rest[1].strip() not in ("0", ""))
        if word == "no" and rest:
            raise HostError(WHY.get(rest[0], rest[0]))
    raise HostError("It did not say how loud it is.")


def in_mesh(server, computer, volume=None, muted=None):
    """Ask or set a computer of MeshCentral. In Windows, the person who is signed in has an output of their own, so it runs as that person where that is possible."""
    win = session.far_mesh.windows(computer)
    return read(session.run(server, computer, script(win, volume, muted), WAIT, as_person=win))


def in_vm(dom, volume=None, muted=None):
    """The same in a running VM, through its guest agent."""
    from . import guest, sound_test
    found = guest.patient_system(dom, 5)
    if not found:
        raise HostError("No guest agent answers in this VM, so the volume inside it can't be reached from here. The page Terminal of this VM installs one.")
    win, mark = found[0] == "windows", "VV" + secrets.token_hex(8)
    text, _kind = session.packed(win, script(win, volume, muted), mark)
    agent = guest.Agent(dom)
    if win:
        _code, out = agent.run(sound_test.POWERSHELL, "-NoProfile", "-NonInteractive", "-EncodedCommand", base64.b64encode(text.encode("utf-16-le")).decode(), wait=WAIT)
    else:
        _code, out = agent.run("/bin/sh", "-c", text, wait=WAIT)
    return read(session.unpacked(win, out, mark))


def over_ssh(target, volume=None, muted=None):
    """The same on a computer that is connected with Connect. target: see connect.target_of()."""
    from . import connect
    mark = "VV" + secrets.token_hex(8)
    text, _kind = session.packed(False, script(False, volume, muted), mark)
    done = connect.ssh_run(target.address, target.manager, "sh", text, port=target.port, timeout=WAIT)
    if mark not in done.stdout:
        raise connect.in_words(done.stderr, target.address, target.manager, done.returncode, True)
    return read(session.unpacked(False, done.stdout, mark))


def told(level):
    """For the report."""
    return "not known" if level is None else json.dumps({"volume": round(level.volume, 3), "muted": level.muted})
