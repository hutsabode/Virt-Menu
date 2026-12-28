"""The compare view: finding differences, and what may be done with an edited file."""
import os
import shutil
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from virtmenu import gpu  # noqa: E402

XML = "<domain><name>a</name><uuid>1</uuid></domain>"
FILES = {gpu.GRUB_CFG: (gpu.GRUB_TEXT, 0o644), gpu.UDEV_RULE: (None, 0o644)}


@pytest.fixture(autouse=True)
def tree(tmp_path, monkeypatch):
    monkeypatch.setattr(gpu, "ROOT", str(tmp_path))
    return tmp_path


def edit(text, was=""):
    return {"was": was, "text": text}


def test_edited_text_is_used():
    line = 'GRUB_CMDLINE_LINUX_DEFAULT="$GRUB_CMDLINE_LINUX_DEFAULT intel_iommu=on"\n'
    new = XML.replace("<name>a", "<title>t</title><name>a")
    xml, files = gpu.take_edits({gpu.GRUB_CFG: edit(line), "xml": edit(new, gpu.fingerprint(XML))}, XML, XML, FILES)
    assert files[gpu.GRUB_CFG] == (line, 0o644) and xml == new
    assert FILES[gpu.GRUB_CFG][0] == gpu.GRUB_TEXT


def test_a_skipped_file_is_left_alone():
    xml, files = gpu.take_edits({gpu.GRUB_CFG: {"was": "", "skip": True}}, XML, XML, FILES)
    assert gpu.GRUB_CFG not in files and files[gpu.UDEV_RULE] == FILES[gpu.UDEV_RULE] and xml == XML


@pytest.mark.parametrize("edits, says", [
    ({"xml": {"was": gpu.fingerprint(XML), "skip": True}}, "not valid"),
    ({"/etc/passwd": {"was": "", "skip": True}}, "not valid"),
    ({gpu.GRUB_CFG: {"was": "", "skip": 1}}, "not valid"),
    ({"/etc/passwd": edit("x")}, "not valid"),
    ({gpu.UDEV_RULE: edit("x")}, "not valid"),                      # that file is to be removed
    ({gpu.GRUB_CFG: "x"}, "not valid"),
    ({gpu.GRUB_CFG: edit('A="never closed\n')}, "error"),
    ({gpu.GRUB_CFG: edit("A=1\n", gpu.fingerprint("something"))}, "changed by something else"),
    ({"xml": edit(XML, gpu.fingerprint(XML + " "))}, "changed by something else"),
    ({"xml": edit("<domain>", gpu.fingerprint(XML))}, "error"),
    ({"xml": edit(XML.replace("<uuid>1", "<uuid>2"), gpu.fingerprint(XML))}, "another VM"),
])
def test_bad_edits_are_refused(edits, says):
    with pytest.raises(gpu.GpuError, match=says):
        gpu.take_edits(edits, XML, XML, FILES)


@pytest.mark.skipif(not shutil.which("udevadm"), reason="needs udevadm")
def test_own_files_pass_their_checks_and_broken_ones_do_not():
    dev = type("D", (), dict(vendor="10de", device="2507", is_gpu=True))
    rules = gpu.udev_rules(["0000:01:00.0"], {"0000:01:00.0": dev})
    assert gpu.check_text(gpu.UDEV_RULE, rules) == ""
    assert gpu.check_text(gpu.UDEV_RULE, rules.replace('SUBSYSTEM!="pci"', 'SUBSYSTEM!="pci')) != ""
    for path, text in ((gpu.DRACUT_CONF, gpu.DRACUT_TEXT), (gpu.INITRAMFS_HOOK, gpu.INITRAMFS_TEXT), (gpu.GRUB_CFG, gpu.GRUB_TEXT)):
        assert gpu.check_text(path, text) == ""


def test_the_parts_that_differ():
    pytest.importorskip("gi")
    try:
        import virtmenu.ui  # noqa: F401
        from virtmenu.compare import blocks, pieces
    except (ImportError, ValueError):
        pytest.skip("needs GTK")
    assert blocks(["a", "b", "c"], ["a", "x", "c", "d"]) == [("replace", 1, 2, 1, 2), ("insert", 3, 3, 3, 4)]
    assert pieces("memory unit='KiB' 4", "memory unit='KiB' 8") == ([(18, 19)], [(18, 19)])


def test_kernel_options_before_and_after(tree):
    compare = pytest.importorskip("virtmenu.compare")
    os.makedirs(tree / "etc/default/grub.d")
    (tree / "etc/default/grub").write_text("GRUB_TIMEOUT=0\nGRUB_CMDLINE_LINUX_DEFAULT='quiet splash'\n#GRUB_CMDLINE_LINUX=old\nGRUB_CMDLINE_LINUX=\"\"\n")
    (tree / "etc/default/grub.d/kdump.cfg").write_text('GRUB_CMDLINE_LINUX_DEFAULT="$GRUB_CMDLINE_LINUX_DEFAULT crashkernel=2G"  # by kdump\n')
    assert gpu.kernel_options() == "quiet splash crashkernel=2G"
    assert gpu.kernel_options(gpu.GRUB_TEXT) == "quiet splash intel_iommu=on iommu=pt crashkernel=2G"
    assert gpu.kernel_options('GRUB_CMDLINE_LINUX="$(reboot)"\n').startswith("$(reboot)")      # read, never run


def test_what_was_looked_at_is_accepted(monkeypatch):
    compare = pytest.importorskip("virtmenu.compare")
    after, files = XML.replace("<name>a", "<title>t</title><name>a"), {gpu.GRUB_CFG: (gpu.GRUB_TEXT, 0o644)}
    monkeypatch.setattr(gpu, "prepare", lambda plan, conn: (dict(vm="a"), {}, XML, after, files, {}))
    changes = compare.setup_changes({}, None)
    assert [c.fixed for c in changes] == [False, False]
    xml, out = gpu.take_edits(compare.edits(changes), XML, after, files)
    assert "<title>t" in xml and out == files


def test_what_was_skipped_is_said_in_the_edits():
    compare = pytest.importorskip("virtmenu.compare")
    a, b = compare.Change("a", None, "x", key="/a", was="1"), compare.Change("b", "y", None, key="/b")
    a.skipped = True
    assert compare.edits([a, b]) == {"/a": {"was": "1", "skip": True}}
