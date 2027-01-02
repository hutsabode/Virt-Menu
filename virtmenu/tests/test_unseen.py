"""What a moved program's window shows where another one covers it, see helper/unseen.h. It was black in the previews of Windows and Linux."""
import os
import shutil
import subprocess

import pytest

HELPER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "helper")
CODE = r"""
#include "unseen.h"
#include <stdio.h>
int main(void)
{
    static uint32_t window[10000], row[100], empty[9];
    for (int x = 0; x < 100; x++) row[x] = x % 5 ? 0x300a24 : 0xffffff;      /* mostly the background, and some letters */
    for (int y = 0; y < 60; y++) see(window + y * 100, row, 100);
    size_t missing = fill_unseen(window, 10000);                             /* the last 40 rows were never seen */
    printf("%zu %06x ", missing, window[9999]);
    printf("%d ", window[5] == (0xffffff | SEEN));                           /* what is real stays */
    for (int y = 0; y < 100; y++) see(window + y * 100, row, 100);
    printf("%zu ", fill_unseen(window, 10000));                              /* now all of it is real */
    missing = fill_unseen(empty, 9);                                         /* nothing to go by */
    printf("%zu %x\n", missing, empty[0]);
}
"""


@pytest.mark.skipif(not shutil.which("gcc") or not os.path.exists("/usr/include/stdio.h"), reason="needs gcc and its headers")
def test_what_was_never_seen_gets_the_background(tmp_path):
    (tmp_path / "t.c").write_text(CODE)
    subprocess.run(["gcc", "-Wall", "-Wextra", "-Werror", "-I", HELPER, str(tmp_path / "t.c"), "-o", str(tmp_path / "t")], check=True)
    assert subprocess.run([str(tmp_path / "t")], capture_output=True, text=True, check=True).stdout.split() == ["4000", "300a24", "1", "0", "9", "0"]
