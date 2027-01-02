"""What differs between Ubuntu, Fedora and openSUSE."""
import os

import pytest

from virtmenu import builder, distro, gpu


@pytest.fixture
def kernel(tmp_path, monkeypatch):
    """SELinux's files in /sys, with the kernel's answer to the question whether libvirt may run a hook."""
    monkeypatch.setattr(gpu, "P", lambda path: str(tmp_path) + path)
    root = tmp_path / "sys/fs/selinux"
    (root / "class/file/perms").mkdir(parents=True)
    (root / "class/file/index").write_text("6")
    (root / "class/file/perms/execute").write_text("14")
    (root / "enforce").write_text("1")

    def answers(text):
        # The kernel answers in the same open file, after what was asked. In a plain file, that is the text behind the question
        asked = "system_u:system_r:virtqemud_t:s0 system_u:object_r:virt_hook_t:s0 6"
        (root / "access").write_text(" " * len(asked) + text)
    return root, answers


@pytest.mark.parametrize("answer, blocked", (
    ("0 ffffffff 0 ffffffff 1 0", True),        # a system that holds the service back, without virtual-virtman's rule
    ("2000 ffffffff 0 ffffffff 1 0", False),    # with it: permission 14 is there
    ("0 ffffffff 0 ffffffff 1 1", False),       # Fedora 45: not allowed, but the service is only watched
    ("", False)))                               # no answer is no reason to warn
def test_the_kernel_says_whether_selinux_blocks_the_hook(kernel, answer, blocked):
    root, answers = kernel
    answers(answer)
    assert distro.hooks_blocked() == blocked


def test_without_selinux_nothing_is_blocked(kernel):
    root, answers = kernel
    answers("0 ffffffff 0 ffffffff 1 0")
    (root / "enforce").write_text("0")
    assert not distro.hooks_blocked()
    os.unlink(root / "enforce")
    assert not distro.hooks_blocked()


def test_a_missing_key_does_not_blame_ubuntu(tmp_path, monkeypatch):
    class Answer:
        def __enter__(self): return self
        def __exit__(self, *_): pass
        def read(self, _n): return b""
    monkeypatch.setattr(builder, "CACHE", str(tmp_path))
    monkeypatch.setattr(builder, "_get", lambda _url: Answer())
    monkeypatch.setattr(builder, "KEYRINGS", (str(tmp_path / "none"),))
    with pytest.raises(builder.BuildError, match="public key is missing"):
        builder.image_of(next(iter(builder.IMAGES)))
