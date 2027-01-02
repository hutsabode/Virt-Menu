"""Reading the screen of a card without its 3D part, see helper/plain.h. An NVIDIA card with the driver nouveau showed nothing: GNOME used 10 bits for each colour there."""
import os
import shutil
import subprocess
import types

import pytest

from virtmenu import picture

HELPER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "helper")
CODE = r"""
#include "plain.h"
#include <stdio.h>
int main(void)
{
    uint32_t orange[] = {0x00ff8040, 0x004080ff, 0xffu << 22 | 0x80u << 12 | 0x40u << 2, 0x40u << 22 | 0x80u << 12 | 0xffu << 2};
    const char *names[] = {"XR24", "XB24", "AR30", "XB30"};
    for (int i = 0; i < 4; i++) {
        uint32_t pixel = orange[i];
        plain_row(&pixel, 1, plain_kind(PLAIN_CODE(names[i][0], names[i][1], names[i][2], names[i][3])));
        printf("%06x ", pixel & 0xffffff);
    }
    printf("%d ", plain_kind(PLAIN_CODE('N', 'V', '1', '2')));               /* a film's format, which isn't a screen's */
    static uint8_t from[200], to[200];
    int wrong = 0;
    for (int i = 0; i < 200; i++) from[i] = (uint8_t)(i * 7);
    for (size_t at = 0; at < 20; at++)                                       /* every start and every end */
        for (size_t n = 0; n < 100; n++) {
            memset(to, 0, sizeof to);
            stream_row(to, from + at, n);
            wrong += memcmp(to, from + at, n) != 0 || to[n];
        }
    printf("%d\n", wrong);
}
"""


@pytest.mark.skipif(not shutil.which("gcc") or not os.path.exists("/usr/include/stdio.h"), reason="needs gcc and its headers")
def test_every_usual_format_becomes_the_same_colour(tmp_path):
    (tmp_path / "t.c").write_text(CODE)
    subprocess.run(["gcc", "-O2", "-Wall", "-Wextra", "-Werror", "-I", HELPER, str(tmp_path / "t.c"), "-o", str(tmp_path / "t")], check=True)
    assert subprocess.run([str(tmp_path / "t")], capture_output=True, text=True, check=True).stdout.split() == ["ff8040"] * 4 + ["0", "0"]


@pytest.mark.parametrize("log, hint", [("64.4 Copying monitor 2 of 2, 1920x1080, from nouveau (/dev/dri/card2).", True), ("7.5 Copying 1920x1080, from amdgpu (/dev/dri/card0).", False)])
def test_the_page_names_the_driver_that_is_the_likely_reason(log, hint):
    pane = types.SimpleNamespace(memory=types.SimpleNamespace(log=lambda: log))
    assert ("ubuntu-drivers" in picture.PicturePane._driver_hint(pane)) == hint
