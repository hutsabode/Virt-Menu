# Crackling PipeWire sound

Patch against 1.30.1 (`patch -p1 < crackle.patch` in the source folder).

- Result: win11-2 rattled on the real computer with latency 10000 and 20000 while mixingEngine was "no". It is clean with latency 46440 and mixingEngine "yes".
  The two were changed together, so which one did it is not known. 46440 with the mixer off was not tried there.
- `sound.py`: PipeWire is now written with mixingEngine="yes" and latency="46440", for new VMs and when PipeWire is chosen on the Sound page.
  `crackles(root)` finds VMs with a smaller reserve. It only looks.
- `advice.py`: such a VM gets a note that leads to its Sound page. "Use this way" there shows the change and asks. No VM and no PipeWire setting of the computer is changed by itself.
- `README.md` and tests: 3 new tests.

Measured with Ubuntu 26.04's QEMU 10.2.1 and PipeWire 1.6.2, a Linux guest without KVM, a steady tone and a virtual output:

| Reserve | PipeWire step | Breaks a second |
|---|---|---|
| 10000 | 256 | 89 |
| 15000, busy computer | 256 | 0.6 |
| 20000, also busy | 256 | 0 |
| 46440, also busy | 256 | 0 |
| 20000 | 1024, forced | 52 |
| 30000 | 1024, forced | 8 |
| 46440 | 1024, forced | 3 |

A VM that plays at 96000 Hz broke about 10 times a second even with 46440, with the mixer on or off. 44100 and 48000 were clean.
The mixer converts to 44100, which adds faint noise (-64 dB under the tone instead of -89).

In and out again took 100 to 101 ms with 30000, 46440 and win11's settings, about 80 of it in the test guest itself.
Not tested: the page itself on screen. One run with 44100 and the mixer off stayed silent; the same run again was clean.

Tests: 709 pass, 1 fails only because 7z was missing in the test system (it fails without the patch too), 22 skipped.
`test/` holds the measuring scripts.

# Checking every VM: sound-check.patch

Goes on top of crackle.patch.

- `core.py`: whenever a VM's definition is new or different, `sound.faults()` looks at it. So a VM is noticed whichever program made or imported it. Not for VMs of
  other computers, nor for VMs that are gone once they are off.
- `sound.py`: `faults()` finds "crackle" (a reserve below 46440) and "account" (a sound folder of an account number that this computer doesn't have). A folder of an account
  that exists here is left alone. `mend()` corrects only that and keeps every other setting. `crackles()` is gone.
- `sound_pages.py`: `ask_about_sound()` shows the change and asks, one VM at a time. It waits while a job, another question, full screen or an unsaved edit is going on.
  A no is kept in the settings under `sound_asked`, with what was asked. Nothing is saved over a change that came in between.
- `compare.review()` has a new option for the words on the button for no.

Tried on screen with libvirt's test driver: a VM that was there at the start (yes) and one imported while the window was open (no, not asked again).
Not tried with QEMU VMs of the system connection. 715 tests pass, the one failure is the missing 7z again.

## pipewire-for-all.patch (2026-12-27, against 1.56.0)

New VMs of this computer's system connection start with PipeWire, also before the sound survey has finished.
Existing persistent VMs whose sound goes through SPICE, PulseAudio, ALSA, OSS or SDL, or nowhere, are offered PipeWire in one card with a tick for each.
JACK and other choices are left alone. The offer comes only if the survey found PipeWire working. Answers are kept per VM and per way of sound.
VMs without a sound card, and without a passed-through card, only get a line in Advice.
Tested in Ubuntu 26.04 (QEMU 10.2.1, libvirt 12.0.0, PipeWire 1.6.2) with software emulation and small Linux VMs: `test/real.sh`, `real2.sh` (the offer), `hear.sh` (the sound).
Not tested: Windows, real hardware, AppArmor, and SPICE sound beside each kind of display (that part is from reading the code).
