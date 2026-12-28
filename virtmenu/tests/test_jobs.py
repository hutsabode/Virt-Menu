"""What the AI may do for a VM: every number and page comes from the program."""
import xml.etree.ElementTree as ET

import pytest

from virtmenu import jobs, menu

VM = """<domain><name>w</name><memory unit='KiB'>16777216</memory><currentMemory unit='KiB'>16777216</currentMemory><vcpu placement='static'>8</vcpu>%s<devices/></domain>"""
SIZES = [(v * 1024,) for v in (4, 8, 16, 24, 32, 48)]


def vm(extra=""):
    return ET.fromstring(VM % extra)


def test_every_job_leads_to_a_page_that_the_menu_knows():
    for job, (_model, node, _words, _local) in jobs.JOBS.items():
        assert menu.area_of(node.format(at="qemu:///system|u")) in ("show", "set"), job


def test_other_computers_get_only_what_works_there():
    assert "share" in jobs.schema(True)["properties"]["job"]["enum"] and "share" not in jobs.schema(False)["properties"]["job"]["enum"]


@pytest.mark.parametrize("text, kind, n", [
    ("set it to 32 gigs of ram", "memory", 32768), ("24GB please", "memory", 24576), ("4096", "memory", 4096), ("512 MB", "memory", 512), ("one and a half gb", "memory", None), ("this one needs more memory", "memory", None), ("the windows 11 vm to 24 gb", "memory", 24576), ("50% more", "memory", None),
    ("give it more memory", "memory", None), ("from 16 to 32 GiB", "memory", 32768), ("16 gb or 32 gb", "memory", None), ("use 8 cores", "processors", 8), ("eight threads", "processors", 8), ("win11 needs more", "processors", None),
    ("add 1.5 gb", "memory", 1536)])
def test_numbers_come_from_the_sentence(text, kind, n):
    assert jobs.number(text, kind) == n


def test_a_number_is_only_added_when_the_sentence_says_so():
    say = jobs.how_said
    assert say("Give it 2 GB of memory", "add") == "exact" and say("set it to 4 cores", "remove") == "exact"
    assert say("give it 2 GB more memory", "add") == "add" and say("add 2 GB", "add") == "add" and say("take 1 GB away", "remove") == "remove"
    assert say("give it more memory", "more") == "more"


def test_sizes_stay_within_the_computer():
    def t(*a):
        return jobs.target("memory", *a, SIZES, 62 * 1024)[0]
    assert t("more", None, 16384) == 32768 and t("more", None, 32768) == 49152 and t("more", None, 49152) is None
    assert t("less", None, 16384) == 8192 and t("add", 8192, 16384) == 24576 and t("remove", 8192, 8192) is None
    assert t("exact", 65536, 16384) is None and t("exact", None, 16384) is None and t("exact", 16384, 16384) is None


def test_only_the_size_changes():
    r = vm()
    jobs.resize(r, "memory", 32768)
    jobs.resize(r, "processors", 12)
    assert jobs.size_now(r, "memory") == jobs.mib(r) == 32768 and r.find("vcpu").text == "12" and r.find("vcpu").get("placement") == "static"
    r = ET.fromstring("<domain><memory unit='GiB'>32</memory><currentMemory unit='GiB'>8</currentMemory><vcpu current='4'>8</vcpu></domain>")
    jobs.resize(r, "memory", 16384)
    jobs.resize(r, "processors", 6)
    assert (jobs.mib(r), jobs.size_now(r, "memory")) == (32768, 16384) and (r.find("vcpu").text, r.find("vcpu").get("current")) == ("8", "6")
    r = ET.fromstring("<domain><memory unit='GiB'>8</memory></domain>")
    jobs.resize(r, "memory", 16384)
    assert jobs.mib(r) == jobs.size_now(r, "memory") == 16384


def test_settings_made_by_hand_are_left_to_the_person():
    assert not jobs.by_hand(vm(), "memory") and jobs.by_hand(vm("<cpu><topology sockets='1' cores='4' threads='2'/></cpu>"), "processors")
    assert not jobs.by_hand(vm("<cpu><topology sockets='1' cores='4' threads='2'/></cpu>"), "memory") and jobs.by_hand(vm("<cpu><numa/></cpu>"), "memory")


def test_a_vm_is_known_by_its_whole_name():
    vms = [("win11", 1), ("win11-AMDGPU", 2), ("Proxmox 9", 3)]
    assert jobs.named("give win11 more memory", vms) == 1 and jobs.named("WIN11-amdgpu has no sound.", vms) == 2 and jobs.named("start proxmox 9", vms) == 3
    assert jobs.named("more memory", vms) is None and jobs.named("a new vm like win11", vms) is None and jobs.named("win11 and proxmox 9", vms) is None
