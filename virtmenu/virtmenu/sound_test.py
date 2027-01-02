"""The test sound of “Find what's wrong”: played on this computer and inside a VM, without anybody having to start something there.

The two together tell where sound gets lost. What this computer plays by itself only needs its own speakers. What the VM plays takes the whole way, and
listen.py hears it at the point where it arrives here. The sound is made here instead of being a file of somebody else's, and it never pauses, so every
silence in the middle of what arrives is a fault on the way and not a part of the music.
"""
import base64
import math
import os
import re
import secrets
import subprocess
import tempfile
import threading
import wave
from array import array

from . import guest, listen, sound
from .bootlog import POWERSHELL
from .core import HostError, libvirt
from .distro import HOST
from .gpu import GpuError

RATE = listen.RATE
NOTE = 0.5                                      # seconds for each note
# What each part of the sound plays: the notes, and how loud the left and the right side are. One side after the other also shows a side that is missing.
C, E, G, HIGH = 523.25, 659.26, 783.99, 1046.5
PARTS = (((C, E, G, E), 1, 0), ((C, E, G, E), 0, 1), ((C, E, G, HIGH), 1, 1))
SECONDS = sum(len(notes) for notes, _l, _r in PARTS) * NOTE
ENOUGH = SECONDS - 2                            # the recorder can miss the beginning, because some VMs only appear in PipeWire once they play
LOUDEST = 9000                                  # of 32767. Clear to hear, and nobody gets a fright


def samples():
    """The test sound, left and right in turn. The wave goes on without a jump from note to note, or each change would click like the fault that is looked for."""
    out, turn = array("h"), 0.0
    left = right = 0.0
    for notes, to_left, to_right in PARTS:
        for tone in notes:
            for _i in range(int(RATE * NOTE)):
                turn += 2 * math.pi * tone / RATE
                v = LOUDEST * (math.sin(turn) + 0.25 * math.sin(2 * turn)) / 1.25       # a little of the octave sounds less like a hearing test
                # A side comes and goes within some hundredths of a second, and one is there before the other has gone
                left += (to_left - left) / 480
                right += (to_right - right) / 480
                out.extend((int(v * left), int(v * right)))
    return out


def store(path):
    """Write the test sound as a WAV file, which every system can play."""
    with wave.open(path, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(samples().tobytes())


def made():
    """The WAV file as bytes, to send it into a VM."""
    fd, path = tempfile.mkstemp(".wav", "virtmenu-test")
    os.close(fd)
    try:
        store(path)
        with open(path, "rb") as f:
            return f.read()
    finally:
        os.unlink(path)


# ------------------------------------------------------------- this computer

def volume(what):
    """(how loud from 0 to 1, muted) of something in PipeWire, or None when it cannot be found out. what: a node's id, or "@DEFAULT_AUDIO_SINK@"."""
    try:
        said = listen.pw("wpctl", "get-volume", str(what))
    except HostError:                           # another session manager than WirePlumber. The test works without this
        return None
    m = re.search(r"Volume: ([\d.]+)( \[MUTED\])?", said)
    return (float(m[1]), bool(m[2])) if m else None


def quiet(level):
    """Whether nobody can hear something at this volume(). An unknown volume counts as loud enough, because a wrong warning would lead astray."""
    return bool(level) and (level[1] or level[0] < 0.02)


def output(found):
    """(name, what people call it) of the output that this computer plays through now, or None. found: listen.objects()."""
    name = ""
    for o in found:
        if o.get("type", "").endswith(":Metadata"):
            for m in o.get("metadata") or ():
                if m.get("key") == "default.audio.sink" and isinstance(m.get("value"), dict):
                    name = m["value"].get("name", "")
    for o in found:
        p = listen.props(o)
        if name and p.get("node.name") == name:
            return name, p.get("node.description") or name
    return None


def here():
    """Play the test sound on this computer. Returns (what to tell the person, whether something is wrong)."""
    out = output(listen.objects())
    if out is None or out[0] == "auto_null":    # that is what PipeWire puts there when a computer has no output at all
        return f"{HOST} has no sound output now, so this computer can't play anything. Look in {HOST}'s sound settings. A sound card that was given to a VM is missing here.", True
    fd, path = tempfile.mkstemp(".wav", "virtmenu-test", os.environ.get("XDG_RUNTIME_DIR") or None)
    os.close(fd)
    try:
        store(path)
        r = subprocess.run(["pw-play", path], stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace", timeout=SECONDS + 10)
    except subprocess.TimeoutExpired:
        return f"PipeWire took the test sound but never finished playing it through {out[1]}. That output hangs. Choose another one in {HOST}'s sound settings.", True
    except OSError as e:
        raise HostError(f"The test sound could not be played: {e}") from e
    finally:
        os.unlink(path)
    if r.returncode:
        return f"PipeWire did not play the test sound. {r.stderr.strip()[-300:]}", True
    level = volume("@DEFAULT_AUDIO_SINK@")
    if quiet(level):
        return f"The test sound went to {out[1]}, but that is {'muted' if level[1] else 'turned down to nothing'}. Turn it up in {HOST}'s sound settings.", True
    loud = f" at {level[0]:.0%} volume" if level else ""
    return f"The test sound was played through {out[1]}{loud}: first left, then right, then both. If you didn't hear it, the trouble is this computer's output or speakers, not the VM.", False


# ------------------------------------------------------------- inside the VM

# The guest agent runs as root, but the sound belongs to the person who is signed in on the VM's screen, so the player has to run as that person.
# When nobody is, as on a server, ALSA plays it directly. $1: the file. It prints one word about how it went, and before that what the VM plays through.
LINUX = r"""
f=$1; id=
[ -n "$(ls -A /sys/class/sound 2>/dev/null | grep '^card')" ] || { echo NOCARD; exit 0; }
for s in $(loginctl list-sessions --no-legend 2>/dev/null | awk '{print $1}'); do
    [ "$(loginctl show-session "$s" -p Class --value)" = user ] && [ -n "$(loginctl show-session "$s" -p Seat --value)" ] || continue
    who=$(loginctl show-session "$s" -p Name --value); id=$(id -u "$who"); break
done
as() { runuser -u "$who" -- env XDG_RUNTIME_DIR=/run/user/$id DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/$id/bus "$@"; }
any=
if [ -n "$id" ]; then
    as wpctl inspect @DEFAULT_AUDIO_SINK@ 2>/dev/null | sed -n 's/.*node\.description = "\(.*\)"/OUTPUT \1/p'
    as wpctl get-volume @DEFAULT_AUDIO_SINK@ 2>/dev/null
    for p in pw-play paplay aplay; do
        command -v $p >/dev/null || continue
        any=1; as timeout 20 $p "$f" 2>&1 && { echo PLAYED; exit 0; }
    done
elif command -v aplay >/dev/null; then
    any=1; timeout 20 aplay -q "$f" 2>&1 && { echo PLAYED; exit 0; }
fi
[ -n "$any" ] && echo FAILED || echo NOPLAYER
"""
# In Windows the guest agent is a service, which has no part in the sound of the person at the screen. A task that belongs to everybody who is signed in
# (S-1-5-4, the same in every language of Windows) runs on that person's desktop. It is taken away again at once.
# Windows plays nothing and gives no error when it has no output, so the player tells by the time it took: 3 means that it was over too soon.
WINDOWS_PLAY = r"""
$t = Get-Date
(New-Object System.Media.SoundPlayer '@FILE@').PlaySync()
if (((Get-Date) - $t).TotalSeconds -lt 3) { exit 3 }
exit 0
"""
WINDOWS = r"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
if (-not (Get-CimInstance Win32_SoundDevice)) { 'NOCARD'; exit 0 }
$name = '@NAME@'
try {
    $act = New-ScheduledTaskAction -Execute '@SHELL@' -Argument '-NoProfile -NonInteractive -WindowStyle Hidden -EncodedCommand @PLAY@'
    $who = New-ScheduledTaskPrincipal -GroupId 'S-1-5-4'
    $set = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
    Register-ScheduledTask -TaskName $name -Action $act -Principal $who -Settings $set | Out-Null
    Start-ScheduledTask -TaskName $name
    # 267011 means that it has not run yet, and 267009 that it runs now
    $said = 267011
    for ($i = 0; $i -lt 80; $i++) {
        Start-Sleep -Milliseconds 500
        $said = (Get-ScheduledTaskInfo -TaskName $name).LastTaskResult
        if ($said -ne 267009 -and $said -ne 267011) { break }
        if ($said -eq 267011 -and $i -gt 20) { break }
    }
    if ($said -eq 0) { 'PLAYED' } elseif ($said -eq 3) { 'SHORT' } elseif ($said -eq 267011 -or $said -eq 2147946720) { 'NOBODY' } else { "Result $said"; 'FAILED' }
} finally {
    Unregister-ScheduledTask -TaskName $name -Confirm:$false -ErrorAction SilentlyContinue
}
"""
# What each word of the scripts means for the person. PLAYED is not here, because then the listening decides.
WORDS = {
    "NOCARD": "The VM's system sees no sound card. Look under Display and sound whether the VM has one. If it does, its system lacks the driver.",
    "NOPLAYER": "The VM's Linux has no program that can play the test sound. Install pipewire-bin or alsa-utils in it, then test again.",
    "NOBODY": "Nobody is signed in to Windows, and only then does it play sound. Sign in on the VM's screen, then test again.",
    "SHORT": "Windows took the test sound but played nothing. Usually it has no sound output then. Look in its sound settings.",
    "FAILED": "The VM could not play the test sound."}
NO_AGENT = ("virtual-virtman can't play the test sound in this VM, because no guest agent answers there. The page Terminal of this VM installs it. "
            "Until then, play something in the VM yourself and press Listen.")


def windows_script(name, path):
    """The script for Windows. The player inside it goes in PowerShell's own coding, so that no quotation mark can be misunderstood on the way."""
    play = base64.b64encode(WINDOWS_PLAY.replace("@FILE@", path).encode("utf-16-le")).decode()
    return WINDOWS.replace("@NAME@", name).replace("@SHELL@", POWERSHELL).replace("@PLAY@", play)


def play_inside(agent, system):
    """Bring the test sound into a running VM and play it there. system: "linux" or "windows". Returns (word, what else the script said). Takes until the sound is
    over, and leaves nothing behind in the VM."""
    # The name can't be guessed, so no program in the VM can put a link of its own in the way of what the agent writes with full rights
    name = f"virtmenu-sound-{secrets.token_hex(8)}"
    if system == "windows":
        path = rf"C:\ProgramData\{name}.wav"    # everybody may read there, and the player runs as whoever is signed in
    else:
        code, folder = agent.run("/bin/mktemp", "-d", "/tmp/virtmenu-sound.XXXXXX")
        if code or not folder.startswith("/tmp/"):
            raise GpuError("The VM did not take the test sound. " + folder[-300:])
        path = f"{folder}/test.wav"
    try:
        agent.write(made(), path)
        if system == "windows":
            script = base64.b64encode(windows_script(name, path).encode("utf-16-le")).decode()
            _code, out = agent.run(POWERSHELL, "-NoProfile", "-NonInteractive", "-EncodedCommand", script, wait=90)
        else:
            agent.run("/bin/chmod", "-R", "a+rX", folder)       # the folder is root's, and the person has to read the file
            _code, out = agent.run("/bin/sh", "-c", LINUX, "sh", path, wait=90)
    finally:
        try:
            agent.run(*((r"C:\Windows\System32\cmd.exe", "/c", "del", path) if system == "windows" else ("/bin/rm", "-rf", folder)), wait=20)
        except (libvirt.libvirtError, GpuError):
            pass                                # the VM went off meanwhile, and what was wrong before that matters more
    words = re.findall(rf"^(PLAYED|{'|'.join(WORDS)})\s*$", out, re.M)
    return (words[-1] if words else "FAILED"), out


def way(root, ours):
    """How far the VM's sound can be followed: "" when virtual-virtman can hear it, otherwise what to tell the person. ours: whether it is a VM of this computer that
    listen.py can hear."""
    if not ours:
        return "It comes out at the computer that the VM runs on, and virtual-virtman can't hear it there."
    kind = sound.current(root)
    if kind == "pipewire":
        return ""
    return {"spice": "This VM's sound goes through SPICE, so you hear it only while virtual-virtman shows the VM's screen over SPICE.",
            "jack": "This VM's sound goes to JACK, so you hear it where its JACK client is connected.",
            "none": "This VM's sound isn't played on this computer at all. Its Sound page changes that. Sound from a card or headset of the VM's own is not affected.",
            }.get(kind, "This VM's sound goes a way that virtual-virtman can't listen to.")


def in_vm(dom, name, ours):
    """Play the test sound in a running VM and listen to what arrives here. name: libvirt's name of the VM. Returns (what to tell the person, whether something
    is wrong)."""
    import xml.etree.ElementTree as ET
    root = ET.fromstring(dom.XMLDesc(0))        # as it runs now, not as it will after its next start
    agent = guest.Agent(dom)
    system = guest.patient_system(dom)
    if not system:
        return NO_AGENT, False
    unheard, over, heard = way(root, ours), threading.Event(), {}

    def hear():
        """Listens on the side while the VM plays."""
        try:
            heard["result"] = listen.listen_until(name, over)
        except HostError as e:
            heard["trouble"] = str(e)
    ear = None
    if not unheard:
        ear = threading.Thread(target=hear, daemon=True, name="sound test")
        ear.start()
    try:
        word, out = play_inside(agent, system[0])
    finally:
        over.set()                              # also after an error, or the recorder would go on
        if ear:
            ear.join(20)
    if word != "PLAYED":
        more = "" if word != "FAILED" else " " + out.replace("FAILED", "").strip()[-300:]
        return WORDS[word] + more, True
    if unheard:
        return f"The VM played the test sound. {unheard}", False
    if "trouble" in heard:
        return f"The VM played the test sound, but virtual-virtman could not listen. {heard['trouble']}", True
    return verdict(heard.get("result"), out)


def verdict(result, out):
    """The words for what arrived here while the VM played. result: what listen_until() heard. out: what the script in the VM printed."""
    through = re.search(r"^OUTPUT (.+?)\s*$", out, re.M)
    inside = f" In the VM, it goes to {through[1]}." if through else ""
    muted = re.search(r"^Volume: ([\d.]+)( \[MUTED\])?", out, re.M)
    if not result or result["seconds"] < 0.5:
        if muted and (muted[2] or float(muted[1]) < 0.02):
            return f"The VM played the test sound, but its own volume is {'muted' if muted[2] else 'turned down to nothing'}. Turn it up in the VM.", True
        if result and quiet(result["level"]):
            # Both places end up in the same number, because QEMU hands the volume that the VM's system sets on its sound card over to PipeWire
            return ("The VM played the test sound, but it is muted or turned down to nothing. That can be the volume inside the VM, or the VM's own volume in "
                    f"{HOST}'s sound settings."), True
        return (f"The VM played the test sound, but nothing arrived on this computer.{inside} The VM may be muted, or it plays through another output, such as a monitor on its graphics "
                "card or its own headset. Look in the VM's sound settings which output is chosen."), True
    rate, seconds, sides = result["rate"], result["seconds"], result["sides"]
    if rate >= listen.FAULTY:
        return f"The VM's test sound arrived here, but it broke off {rate:g} times a second. That is what you hear as crackling or rattling, and it happens before the sound reaches your speakers.", True
    if rate:                                    # the test sound has no pauses, so even one is a fault. But one alone can come from a busy moment
        return "The VM's test sound arrived here, but it broke off once or twice. That can be chance, when the computer was busy. Test again: if it happens each time, compare the settings below.", True
    if not all(sides):
        return f"Only the {'left' if sides[0] else 'right'} side of the VM's test sound arrived here. Look at the balance in the VM's sound settings.", True
    if seconds < ENOUGH:
        return f"Only {seconds:.0f} of the {SECONDS:.0f} seconds that the VM played arrived here.", True
    level = result["level"]
    low = f" It is very quiet, though, at {level[0]:.0%} volume." if level and level[0] < 0.3 else ""
    return f"The VM's test sound arrived here whole, on both sides.{low} If you didn't hear it now, but heard the one from this computer, look at the volume and the output of this VM in {HOST}'s " \
           "sound settings.", False
