"""The part of the Debug report that says which programs are late with their sound. The tables are as pw-top prints them."""
from virtmenu import debug

HEAD = "S   ID  QUANT   RATE    WAIT    BUSY   W/Q   B/Q  ERR FORMAT           NAME \n"


def table(errors):
    return HEAD + ("S   30      0      0    ---     ---   ---   ---     0                  Dummy-Driver\n"
                   f"R   58   1024  48000  71.5us   9.2us  0.00  0.00    0    S32LE 2 48000 alsa_output.hdmi\n"
                   f"R   91    256  48000  20.1us 900.0us  0.00  0.17  {errors}    F32LE 2 48000  + Kodi\n")


def test_it_names_what_is_late(monkeypatch):
    monkeypatch.setattr(debug, "sh", lambda *cmd, **_k: "CLS RTPRIO  NI COMMAND\n RR     88   - data-loop.0\n TS      -   0 bash" if cmd[0] == "ps" else table(3) + table(3) + table(5) + table(9))
    said = debug.sound_now()
    assert "last seconds: Kodi: 6\n" in said and "Dummy" not in said and "alsa_output.hdmi" in said
    assert "RR     88   - data-loop.0" in said and "bash" not in said


def test_without_pipewire_it_says_why(monkeypatch):
    monkeypatch.setattr(debug, "sh", lambda *_c, **_k: "(could not run: no pw-top)")
    assert "no pw-top" in debug.sound_now()
