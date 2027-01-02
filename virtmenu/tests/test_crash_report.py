"""What a Debug report says about a VM whose QEMU broke down."""
import pytest

pytest.importorskip("libvirt")
from virtmenu import debug, watch  # noqa: E402

TIMEOUT = """[Thu Dec 31 23:17:56 2026] ata3.00: exception Emask 0x0 SAct 0x0 SErr 0x0 action 0x6 frozen
[Thu Dec 31 23:17:56 2026] ata3.00: cmd b0/d0:01:00:4f:c2/00:00:00:00:00/00 tag 7 pio 512 in
                                    res 40/00:01:00:4f:c2/00:00:00:00:00/00 Emask 0x4 (timeout)"""


def test_apparmors_usual_lines_dont_push_out_the_others():
    """The real report had 120 of them and not one line from the time of the crash."""
    usual = '[Thu Dec 31 23:30:48 2026] audit: type=1400 audit(1.1:3757): apparmor="STATUS" operation="profile_replace" profile="unconfined" name="libvirt-a3c64c56"'
    denied = '[Thu Dec 31 23:30:49 2026] audit: type=1400 audit(1.1:3758): apparmor="DENIED" operation="open" profile="libvirt-a3c64c56" name="/x"'
    said = debug.kernel_lines("\n".join([TIMEOUT, "[Thu Dec 31 23:18:00 2026] wlp1: associated", "   more about that", *[usual] * 500, denied]))
    assert said == TIMEOUT + "\n" + denied


def test_the_lines_around_a_crash(tmp_path, monkeypatch):
    asked = []
    monkeypatch.setattr(debug, "sh", lambda *cmd, **_k: asked.append(cmd) or "Dec 31 23:17:56 pc kernel: ata3.00: failed command: SMART")
    assert debug.crashes(str(tmp_path)) == "(none)" and not asked
    (tmp_path / "pc-7.log").write_text("x\n2027-01-01 04:18:28.738+0000: shutting down, reason=crashed\n2027-01-01 05:00:00.000+0000: shutting down, reason=shutdown\n")
    said = debug.crashes(str(tmp_path))
    assert said.startswith("pc-7 broke down at ") and "failed command: SMART" in said and said.count("broke down") == 1
    assert "--since=@1798777018" in asked[0] and "--until=@1798777128" in asked[0]


def test_a_disk_that_does_not_answer_is_named():
    assert [p["id"] for p in watch.match(TIMEOUT, "kernel")] == ["disk-silent"]
    assert [p["id"] for p in watch.match("I/O error, dev sdb, sector 2048 op 0x0:(READ)", "kernel")] == ["disk-silent"]
    assert not watch.match("I/O error, dev sr0, sector 0", "kernel")            # a scratched CD is no matter for Warnings
