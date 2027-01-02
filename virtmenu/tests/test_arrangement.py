"""Does the Linux helper understand what desktops say about their screens? The answers here are real ones."""
import shutil
import subprocess
from pathlib import Path

import pytest

HELPER = Path(__file__).resolve().parent.parent / "helper"
FLAGS = ["-std=gnu17", "-DEGL_NO_X11", "-DEGL_EGLEXT_PROTOTYPES", "-DGL_GLEXT_PROTOTYPES"]

# KDE Plasma 6.6 in ubuntu-studio-26.04-NVIDIA. The simulated screen is switched off and comes first. Up to 2.6.3 the helper stopped there,
# and the mouse landed in wrong places on both others.
KWIN = """Screens
=======
Number of Screens: 3

Screen 0:
---------
Name: Virtual-1
Enabled: 0
Screen 1:
---------
Name: DP-2
Enabled: 1
Geometry: 0,1080,1920x1080
Physical size: 478x260mm
Scale: 1
Refresh Rate: 60000
Adaptive Sync: incapable
Screen 2:
---------
Name: DP-3
Enabled: 1
Geometry: 0,0,1920x1080
Physical size: 1600x900mm
Scale: 1
Refresh Rate: 60000
Adaptive Sync: incapable

Compositing
===========
Compositing is active
"""
OFF = "Name: Virtual-1\nEnabled: 0\n"

XRANDR = """Screen 0: minimum 320 x 200, current 1920 x 2200, maximum 16384 x 16384
Virtual-1 connected (normal left inverted right x axis y axis)
\tCONNECTOR_ID: 41 
\t\tsupported: 41
   1280x800      74.99 +
DP-2 connected primary 1920x1080+0+1120 (normal left inverted right x axis y axis) 478mm x 260mm
\tEDID: 
\t\t00ffffffffffff0022f0a1b2c3d4e5f6
\t\t0a1f0103803c22782a
\tCONNECTOR_ID: 87 
\t\tsupported: 87
   1920x1080     60.00*+
DP-3 connected 1920x1080+0+0 (normal left inverted right x axis y axis) 1600mm x 900mm
   1920x1080     60.00*+
HDMI-1 disconnected (normal left inverted right x axis y axis)
"""

# "main" is renamed while the helper is read in, so the field of that name in struct output is called helper_main here, too.
PROGRAM = """#define main helper_main
#include "linux.c"
/* The line to another computer needs the TLS library, which isn't there for a test. Nothing here uses it. */
int far_ready(void) { return 0; }
int far_alone(void) { return 0; }
int far_secret(void) { return 0; }
int far_linked(void) { return 0; }
int far_first(void) { return 0; }
intptr_t far_dial(void) { return -1; }
int run_line(int drives) { (void)drives; return 1; }
int far_command(int argc, const char *const *argv, int (*put_in)(void), int (*take_out)(void)) { (void)argc; (void)argv; (void)put_in; (void)take_out; return 1; }
const struct far_bar *far_bar(void) { return 0; }
void far_mark_alone(int on) { (void)on; }
void far_bar_start(void) {}
/* Nor the files of this computer for another one */
void drives_start(void) {}
int drives_can(void) { return 0; }
int drives_want(uint32_t level, uint32_t how, const uint8_t *pictures, size_t size) { (void)level; (void)how; (void)pictures; (void)size; return 0; }
#undef main
int main(int argc, char **argv)
{
    if (argc > 1 && !strcmp(argv[1], "free")) {             /* the HP is known at the bottom, the LG is not known */
        struct spot *hp = &common->spot[0], *lg = &common->spot[1];
        atomic_store(&hp->w, 1920); atomic_store(&hp->h, 1080); atomic_store(&lg->w, 1920); atomic_store(&lg->h, 1080);
        set_place(hp, (struct desk){1920, 2160, 0, 1080});
        int sure = infer_place(1, 2);
        return !printf("%d %.0f %.0f %.0f %.0f\\n", sure, lg->desk.w, lg->desk.h, lg->desk.x, lg->desk.y);
    }
    static char text[1 << 16];
    struct output out[16];
    double whole[2] = {0};
    text[fread(text, 1, sizeof text - 1, stdin)] = 0;
    int n = argc > 1 && !strcmp(argv[1], "x11") ? read_xrandr(text, out, 16, whole) : read_kwin(text, out, 16);
    for (int i = 0; i < n; i++)
        printf("%s %.0f %.0f %.0f %.0f %d %u %s\\n", out[i].name, out[i].x, out[i].y, out[i].w, out[i].h, out[i].helper_main, out[i].id, out[i].edid);
    printf("%.0f %.0f\\n", whole[0], whole[1]);
}
"""


@pytest.fixture(scope="module")
def reader(tmp_path_factory):
    """The helper's own code with another start, which reads an answer and prints what it understood."""
    if not shutil.which("cc"):
        pytest.skip("no compiler")
    folder = tmp_path_factory.mktemp("reader")
    (folder / "t.c").write_text(PROGRAM)
    others = [str(HELPER / f) for f in ("link.c", "split.c", "desk.c", "stills.c", "share.c", "share_linux.c", "show.c", "jpeg.c", "rfx.c", "show_linux.c", "version.c")]
    done = subprocess.run(["cc", *FLAGS, "-w", "-I", str(HELPER), str(folder / "t.c"), *others, "-o", str(folder / "t"), "-lpthread", "-ldl", "-lm"],
                          capture_output=True, text=True, check=False)
    if done.returncode and "No such file" in done.stderr:
        pytest.skip("headers are missing")
    assert not done.returncode, done.stderr

    def read(kind, text):
        out = subprocess.run([str(folder / "t"), kind], input=text, capture_output=True, text=True, check=True).stdout
        return [line.split() for line in out.splitlines()]
    return read


BOTH = [["DP-2", "0", "1080", "1920", "1080"], ["DP-3", "0", "0", "1920", "1080"]]


@pytest.mark.parametrize("text", [
    KWIN,                                                                       # as it came from the VM
    KWIN.replace("Screen 0:\n---------\n" + OFF, ""),                           # nothing is switched off
    KWIN.replace(OFF, OFF + "Screen 7:\n---------\n" + OFF),                    # two are
    KWIN.replace("\nCompositing\n", "Screen 3:\n---------\n" + OFF + "\nCompositing\n"),     # one at the end, too
])
def test_kde_with_a_screen_that_is_switched_off(reader, text):
    got = reader("kwin", '{"type":"s","data":["KWin Support Information:\\n\\n' + text.replace("\n", "\\n") + '"]}')
    assert [line[:5] for line in got[:-1]] == BOTH


def test_x11_leaves_out_what_shows_no_picture(reader):
    *screens, whole = reader("x11", XRANDR)
    assert screens == [["DP-2", "0", "1120", "1920", "1080", "1", "87", "22f0a1b2c3d4e5f6"], ["DP-3", "0", "0", "1920", "1080", "0", "0"]]
    assert whole == ["1920", "2200"]                                            # the mouse is spread over this, gaps included


def test_a_monitor_that_could_not_be_measured_gets_the_free_part(reader):
    """The log of a VM said: "The pointer was not found on monitor 2". Its clicks then landed twice as far down."""
    assert reader("free", "") == [["2", "1920", "2160", "0", "0"]]
