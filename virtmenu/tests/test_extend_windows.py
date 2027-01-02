"""SPICE shows only the virtual screen, so the helper in Windows has to get that one onto the desktop, also when the VM's card has two monitors."""
import os
import re
import shutil
import subprocess

import pytest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.mark.parametrize("monitors, lines", [
    (2, ["start: card1@0 card2@1920 virtual1@3840", "only the card: card1@0 card2@1920", "for SPICE: card1@0 card2@1920 virtual1@3840",
         "back again: card1@0 card2@1920", "taken apart: card1@0 card2@1920 virtual1@3840"]),
    (1, ["start: card1@0 virtual1@1920", "only the card: card1@0", "for SPICE: card1@0 virtual1@1920", "back again: card1@0", "taken apart: card1@0 virtual1@1920"])])
def test_the_virtual_screen_comes_back_beside_the_cards_monitors(tmp_path, monitors, lines):
    if not shutil.which("cc") or subprocess.run(["cc", "-E", "-include", "stdlib.h", "-x", "c", os.devnull], capture_output=True).returncode:
        pytest.skip("there is no C compiler here, or not the headers of the C library")
    with open(f"{HERE}/helper/capture.c", encoding="utf-8") as f:
        helper = f.read()
    reading = re.search(r"static DISPLAYCONFIG_PATH_INFO \*read_paths.*?(?=/\* What the monitor calls itself)", helper, re.S)[0]
    arranging = re.search(r"/\* Leaves out the paths that are marked.*?(?=/\* Gives the virtual screens beside)", helper, re.S)[0]
    with open(f"{HERE}/tests/extend_windows.c", encoding="utf-8") as f:
        (tmp_path / "e.c").write_text(f.read().replace("/* HELPER */", reading + arranging), encoding="utf-8")
    subprocess.run(["cc", "-std=gnu17", "-Wall", "-Wno-unused-but-set-variable", str(tmp_path / "e.c"), "-o", str(tmp_path / "e")], check=True)
    out = subprocess.run([str(tmp_path / "e"), str(monitors)], capture_output=True, text=True, timeout=10)
    assert (out.returncode, out.stderr) == (0, "")
    assert out.stdout.splitlines() == lines
