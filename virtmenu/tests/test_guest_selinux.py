"""A Linux whose guest agent may not install anything, such as Fedora with SELinux: Add Deskflow says so, and names the way that works."""
import pytest

from virtmenu import guest


class Agent:
    """The VM's guest agent. says: what mktemp, the first step of an installation, answers."""
    def __init__(self, code, says):
        self.answer, self.ran = (code, says), []

    def run(self, path, *args, wait=120):
        self.ran.append(path)
        return self.answer


def test_selinux_is_named_with_the_way_that_works():
    # the words of Fedora 45, whose agent runs as virt_qemu_ga_t
    agent = Agent(1, "mktemp: failed to create directory via template ‘/root/virtmenu.XXXXXX’: Permission denied")
    with pytest.raises(guest.GpuError) as e:
        guest.agent_put(agent, "linux", {})
    assert "SELinux" in str(e.value) and "Deskflow CD" in str(e.value) and "sudo sh install.sh" in str(e.value)
    assert agent.ran == ["/bin/mktemp"]                 # nothing else was tried


def test_another_reason_is_told_as_it_is():
    with pytest.raises(guest.GpuError) as e:
        guest.agent_put(Agent(1, "mktemp: No space left on device"), "linux", {})
    assert "No space left" in str(e.value) and "SELinux" not in str(e.value)
