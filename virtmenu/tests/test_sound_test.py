"""The test sound of “Find what's wrong”: what it is made of, how it gets into a VM, and what is said about what arrives. A real VM and PipeWire are not needed."""
import base64
import io
import re
import threading
import wave
import xml.etree.ElementTree as ET
from array import array

import pytest

from virtmenu import guest, listen, sound_test
from virtmenu.gpu import GpuError

GOOD = {"rate": 0.0, "seconds": 5.9, "sides": (True, True), "level": (1.0, False)}
VM = "<domain><devices><sound model='ich9'/>%s</devices></domain>"
PIPEWIRE = "<audio id='1' type='pipewire'/>"


@pytest.fixture(scope="module")
def made():
    return sound_test.made()


def test_the_sound_is_whole_and_uses_both_sides(made):
    """A pause of its own would count as a fault of the VM."""
    with wave.open(io.BytesIO(made)) as w:
        assert (w.getnchannels(), w.getframerate(), w.getnframes()) == (2, 48000, sound_test.SECONDS * 48000)
        s = array("h", w.readframes(w.getnframes()))
    assert listen.breaks(s) == (0.0, sound_test.SECONDS)
    second = lambda n, side: max(map(abs, s[n * 96000 + side:(n + 1) * 96000:2]))
    assert second(1, 0) > 5000 and second(1, 1) < 10 and second(3, 1) > 5000 and second(3, 0) < 10       # left alone, then right alone
    assert second(5, 0) > 5000 and second(5, 1) > 5000


class Agent:
    """Stands in for the guest agent. says: what the player's script prints."""

    def __init__(self, says="PLAYED", breaks_down=False):
        self.says, self.breaks_down, self.files, self.ran = says, breaks_down, {}, []

    def run(self, *args, wait=0):
        self.ran.append(args)
        if args[0].endswith("mktemp"):
            return 0, "/tmp/virtmenu-sound.abc123"
        if args[1:2] == ("-c",) or "-EncodedCommand" in args:
            if self.breaks_down:
                raise GpuError("The VM did not finish in time.")
            return 0, self.says
        return 0, ""

    def write(self, data, path):
        self.files[path] = data


@pytest.mark.parametrize("system", ["linux", "windows"])
@pytest.mark.parametrize("fails", [False, True])
def test_nothing_stays_in_the_vm(system, fails, made):
    a = Agent(breaks_down=fails)
    if fails:
        with pytest.raises(GpuError):
            sound_test.play_inside(a, system)
    else:
        assert sound_test.play_inside(a, system)[0] == "PLAYED"
    (path, data), = a.files.items()
    assert data == made and any(path.startswith(x) for x in a.ran[-1][1:]) and ("del" in a.ran[-1] or a.ran[-1][0] == "/bin/rm")


def test_windows_gets_a_script_that_plays_the_file_and_leaves_no_task():
    text = sound_test.windows_script("virtmenu-sound-1", r"C:\ProgramData\x.wav")
    play = base64.b64decode(re.search(r"-EncodedCommand (\S+)'", text)[1]).decode("utf-16-le")
    assert r"'C:\ProgramData\x.wav'" in play and "PlaySync" in play
    assert "@" not in re.sub(r"@\{", "", text) and "Unregister-ScheduledTask" in text.split("finally")[1]


@pytest.fixture
def vm(monkeypatch):
    """in_vm() with a VM that says and sounds like the test wants it. Returns what the person reads, and whether it is a fault."""
    def ask(says="PLAYED", result=GOOD, audio=PIPEWIRE, ours=True, system=("linux", "Ubuntu")):
        heard = []

        def until(_name, over):
            assert over.wait(5)                 # it has to be told when the VM is done
            heard.append(1)
            return result
        monkeypatch.setattr(guest, "Agent", lambda _dom: Agent(says))
        monkeypatch.setattr(guest, "patient_system", lambda _dom: system)
        monkeypatch.setattr(listen, "listen_until", until)
        dom = type("Dom", (), {"XMLDesc": lambda _s, _f: VM % audio})()
        text, wrong = sound_test.in_vm(dom, "a", ours)
        return text, wrong, bool(heard)
    return ask


def test_a_whole_sound_is_good(vm):
    text, wrong, heard = vm()
    assert heard and not wrong and "whole" in text and "quiet" not in text
    assert "quiet" in vm(result={**GOOD, "level": (0.2, False)})[0]


@pytest.mark.parametrize("says, result, words", [
    ("PLAYED", None, "nothing arrived"),                                                        # it never showed up in PipeWire
    ("OUTPUT HDMI 1\nVolume: 0.80\nPLAYED", None, "it goes to HDMI 1"),                         # the VM's own card plays it
    ("Volume: 0.80 [MUTED]\nPLAYED", {**GOOD, "seconds": 0, "level": (0, True)}, "its own volume is muted"),
    ("PLAYED", {**GOOD, "seconds": 0, "level": (0.5, True)}, "muted or turned down"),
    ("PLAYED", {**GOOD, "rate": 80}, "broke off 80 times a second"),
    ("PLAYED", {**GOOD, "rate": 0.2}, "once or twice"),
    ("PLAYED", {**GOOD, "seconds": 4, "sides": (True, False)}, "Only the left side"),
    ("PLAYED", {**GOOD, "seconds": 2}, "Only 2 of the 6 seconds"),
    ("NOCARD", None, "no sound card"), ("NOPLAYER", None, "no program"), ("NOBODY", None, "signed in to Windows"), ("SHORT", None, "played nothing"),
    ("aplay: broken\nFAILED", None, "aplay: broken"), ("", None, "could not play")])
def test_each_fault_has_its_own_words(vm, says, result, words):
    text, wrong, _heard = vm(says, result)
    assert wrong and words in text


def test_what_cannot_be_heard_here_is_said_and_not_called_a_fault(vm):
    for audio, word in (("<audio id='1' type='spice'/>", "SPICE"), ("<audio id='1' type='jack'/>", "JACK"), ("<audio id='1' type='none'/>", "isn't played")):
        text, wrong, heard = vm(audio=audio)
        assert word in text and not wrong and not heard
    text, wrong, heard = vm(ours=False)
    assert "the computer that the VM runs on" in text and not wrong and not heard
    text, wrong, heard = vm(system=None)
    assert text == sound_test.NO_AGENT and not wrong and not heard


def test_a_quiet_vm_is_not_taken_for_a_silent_one(monkeypatch, made):
    """At a volume of 20% in PipeWire, less than a hundredth of the sound is left."""
    with wave.open(io.BytesIO(made)) as w:
        s = array("h", (int(v * 0.008) for v in array("h", w.readframes(w.getnframes()))))
    monkeypatch.setattr(listen, "objects", list)
    monkeypatch.setattr(listen, "stream", lambda _found, _name: 7)
    monkeypatch.setattr(listen, "record", lambda _vm, _wait: s)
    monkeypatch.setattr(sound_test, "volume", lambda _what: (0.2, False))
    got = listen.listen_until("a", threading.Event())
    assert got["seconds"] > 5.5 and not got["rate"] and got["sides"] == (True, True)


def test_a_vm_that_never_plays_ends_the_listening(monkeypatch):
    over = threading.Event()
    monkeypatch.setattr(listen, "objects", lambda: over.set() or [])
    assert listen.listen_until("a", over) is None


def test_this_computer(monkeypatch):
    node = lambda name, words: {"id": 5, "type": "PipeWire:Interface:Node", "info": {"props": {"node.name": name, "node.description": words}}}
    default = lambda name: {"id": 1, "type": "PipeWire:Interface:Metadata", "metadata": [{"subject": 0, "key": "default.audio.sink", "value": {"name": name}}]}
    played = []
    monkeypatch.setattr(sound_test.subprocess, "run", lambda args, **_k: played.append(args) or type("R", (), {"returncode": 0, "stderr": ""})())
    monkeypatch.setattr(sound_test, "volume", lambda _what: level)
    level = (0.4, False)
    for found in ([], [node("auto_null", "Dummy Output"), default("auto_null")]):
        monkeypatch.setattr(listen, "objects", lambda f=found: f)
        assert sound_test.here()[1] and not played
    monkeypatch.setattr(listen, "objects", lambda: [node("x", "Speakers"), default("x")])
    text, wrong = sound_test.here()
    assert played[0][0] == "pw-play" and "Speakers at 40% volume" in text and not wrong
    level = (0.4, True)
    assert "muted" in sound_test.here()[0] and sound_test.here()[1]
    level = None                                # WirePlumber's tool is not there
    assert not sound_test.here()[1]


def test_volume_reads_wireplumbers_words(monkeypatch):
    for said, want in (("Volume: 0.40\n", (0.4, False)), ("Volume: 1.00 [MUTED]\n", (1.0, True)), ("", None)):
        monkeypatch.setattr(listen, "pw", lambda *_a, s=said, **_k: s)
        assert sound_test.volume(3) == want
