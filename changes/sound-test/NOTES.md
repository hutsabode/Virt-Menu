# Test sound in “Find what's wrong”

Patch against 1.66.0 (`patch -p1 < sound-test.patch` in the source folder). The version number is unchanged, and so is the helper.

- `sound_test.py` (new): makes the test sound (6 seconds: left, right, both), plays it here with `pw-play`, and plays it in a VM through the guest agent.
  Linux: as the person who is signed in, with pw-play, paplay or aplay, and as root with aplay when nobody is. Windows: a task for whoever is signed in, which is removed at once.
  The file is removed from the VM afterwards, also after an error.
- `listen.py`: `listen_until()` listens for as long as the VM plays. It goes by the loudness of the recording, because a low volume left too little for the fixed limit.
- `diagnose_page.py`: “Test the sound”, “Only this computer” and “Only the VM”, the same for every VM. What stands in the way is said when one is pressed.
- `diagnose.py`, `jobs.py`: words that lead there. `README.md`: a paragraph. `tests/test_sound_test.py`: new tests.

Tried with Ubuntu 24.04's QEMU 8.2, PipeWire 1.0.5, libvirt and a small Linux VM without KVM, through the real guest agent, and by pressing the buttons in the real window:
whole sound, muted in the VM, only the left side, no sound card, a reserve of 10000 (broke off, 0.2 and 0.9 times a second), VM off, and leaving the page meanwhile.
A mute inside the VM shows up as the VM's volume in PipeWire, because QEMU hands it over. So the text names both places.

Not tried: Windows (its script was only checked for syntax), a VM with a desktop (the script ran on its own, with stand-ins for loginctl and runuser), real speakers, AppArmor.
