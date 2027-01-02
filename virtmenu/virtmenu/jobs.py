"""What the AI can do for a VM that exists: open the right page, or propose more or less memory or processors.

The model only says which job a sentence means. The pages, the words that the person reads and every number come from here,
so the model can neither invent a setting nor change one. The person approves each change.
"""
import re

from .details import mib, put_mib

# job: (what the model reads, the page, what the person reads, only for VMs on this computer)
# The model reads only the first text of each job, so that text has to tell the job apart from its neighbours: "bad-sound" and "sound", for example,
# lead to different pages. The complaints lead to "Find what's wrong", because a fixed answer could only cover the problems we already know.
JOBS = {
    "memory": ("how much memory (RAM) the VM has", "hardware|{at}|memory", "Here you choose how much memory the VM gets.", False),
    "processors": ("how many processors, cores or threads the VM has", "hardware|{at}|cpu", "Here you choose how many processor threads the VM gets.", False),
    "dark": ("the monitor or screen of the VM's own graphics card (NVIDIA, AMD) stays dark or does not come up", "virtual|{at}",
             "For a monitor that stays dark: shut the VM down, then press Reset below “The card's own monitor stays dark” on this page, and start the VM again. "
             "If it stays dark, make a Debug report while the VM runs.", True),
    "screens": ("turn on or set up SPICE, VNC, RDP (Remote Desktop) or the virtual screen", "virtual|{at}",
                "This page turns the VM's screens on or off. For RDP, the system in the VM has to allow it, too.", False),
    "picture": ("show the picture of the VM's graphics card in this window (Direct GPU Access)", "picture|{at}", "This page sets up the picture of the VM's card in this window.", True),
    "share": ("use this computer's mouse and keyboard on the VM's own monitor, or the pointer does not go there", "share|{at}",
              "This page sets up the mouse and keyboard for the VM. Open the grid from there to say where its screen stands.", True),
    "in-vm": ("show another VM or virtual-virtman itself on a monitor that is plugged into this running VM, or give such a monitor back", "invm|{at}", "Here you choose what this VM's monitors show. Read the warning first.", True),
    "inside": ("nested virtualization: run virtual-virtman, Hyper-V, VirtualBox, QEMU/KVM or other VMs inside this VM", "inside|{at}", "This page prepares the VM for running VMs of its own, and says what it still lacks.", True),
    "cards": ("give the VM a graphics card or other real hardware inside this computer, or take it away", "gpu|{at}", "Here you choose the real hardware that the VM gets.", True),
    "usb": ("give the VM a USB device that is plugged into this computer, such as a webcam or headset, or take it away", "screen|{at}",
            "Choose the device in the list below the VM's screen, then press Add or Remove.", True),
    "bad-sound": ("the VM makes sound, but it sounds bad or strange in any way: it crackles, rattles, stutters, is distorted or lags", "wrong|{at}|sound",
                  "Press Test the sound: virtual-virtman plays a sample here and in the VM, and says where it goes wrong. Then choose a VM whose sound is good, and press Compare.", False),
    "sound": ("the VM has no sound at all, or choose how its sound is played", "hardware|{at}|sound", "The VM's sound is on this page, with the way it reaches you. Find what's wrong, under Tools, plays a test sound and says where it gets lost.", False),
    "disks": ("the VM's disks, their type or size", "hardware|{at}|disks", "These are the VM's disks.", False),
    "discs": ("put in or take out a CD, ISO file, floppy or USB stick", "hardware|{at}|disc", "Here you change what is in this drive. The VM's other drives and sticks are in the list. For a CD, the button Put in a CD below the VM's screen is quicker.", False),
    "network": ("the VM's network card, or it has no internet", "hardware|{at}|network", "This is the VM's network card, with the network it is plugged into.", False),
    "firmware": ("the VM's BIOS, UEFI, Secure Boot or TPM, for example because Windows 11 asks for them", "hardware|{at}|firmware", "Here you choose the VM's firmware, Secure Boot and the TPM.", False),
    "boot-order": ("which disk or disc the VM starts from first", "hardware|{at}|boot", "Here you choose what the VM starts from.", False),
    "drivers": ("Windows drivers from Fedora (VirtIO)", "vmdrivers|{at}", "This page shows the Windows drivers that the VM has.", False),
    "backup": ("back up the VM to another drive, restore it from a backup, or get a deleted file back", "backups|{at}", "Here you make backups of the VM, and get the whole VM or single files back.", True),
    "notes": ("write down whose the VM is, what is good to know about it, or what was done on it", "notes|{at}", "Here you write down whose the VM is, what is good to know, and what you did. I don't read it.", False),
    "snapshots": ("save the state of the VM, or go back to one", "snapshots|{at}", "Here you take snapshots and go back to them.", False),
    "terminal": ("a command line inside the VM", "terminal|{at}", "This is a command line inside the VM.", False),
    "power": ("start, stop, restart, suspend or force off the VM", "power|{at}", "Start or stop the VM with these buttons. I don't press them for you.", False),
    "delete": ("delete or remove the whole VM", "facts|{at}", "I don't delete VMs. To do it yourself, right-click the VM in the list of all VMs and choose Delete. It asks what to erase.", False),
    "copy": ("clone or copy the VM", "clone|{at}", "Here you make a copy of the VM.", False),
    "speed": ("the VM is slow, or stutters or hangs for a moment", "wrong|{at}|speed", "Choose a VM that runs well, and press Compare.", False),
    "busy": ("show how busy the VM is: its use of processors, memory and disks", "hardware|{at}|performance", "This page shows how busy the VM is.", False),
    "fault": ("the VM crashes, hangs, will not start or does not boot", "wrong|{at}|start",
              "Choose a VM that works, and press Compare. A Debug report collects what the VM, libvirt and the kernel said.", False),
}
OTHER = {"question": "they ask for facts or an explanation that is not about doing one of the jobs above",
         "none": "nothing above fits, or it is not about this VM"}
# Ways to change a size. A closed list keeps the model from inventing one.
HOW = ("open", "more", "less", "add", "remove", "exact")
# A number without a unit counts as GiB, because that is how people talk about memory. number() makes an exception for large ones.
UNITS = {"g": 1024, "gb": 1024, "gib": 1024, "gig": 1024, "gigs": 1024, "gigabyte": 1024, "gigabytes": 1024, "m": 1, "mb": 1, "mib": 1, "": 1024}
WORDS = {w: n for n, w in enumerate("one two three four five six seven eight nine ten eleven twelve".split(), 1)}
# Words that show the sentence is about a VM that does not exist yet, so the name of an existing one in it is only an example ("like win11").
NEW = re.compile(r"\b(create|make|build|install|new|another|separate|copy|clone|like)\b", re.I)


def available(local):
    """The jobs that work for this VM. Some need the hardware of this computer, so they are left out for a VM on another one."""
    return {k: j for k, j in JOBS.items() if local or not j[3]}


def schema(local):
    """The only shape an answer can have. The engine enforces it, so the answer never has to be checked for made-up jobs."""
    return {"type": "object", "properties": {"job": {"enum": [*available(local), *OTHER]}, "how": {"enum": list(HOW)}}, "required": ["job", "how"], "additionalProperties": False}


def prompt(now, local):
    """now: what is known about the VM, in one sentence."""
    lines = "\n".join(f"- {k}: {j[0]}" for k, j in available(local).items()) + "\n" + "\n".join(f"- {k}: {t}" for k, t in OTHER.items())
    return f"""You sort what a person says about one virtual machine (VM) in the program virtual-virtman into one job.
{now}

Jobs:
{lines}

Rules:
- job: the one that fits best. A complaint belongs to the job that repairs it. "How do I" and "can I" belong to the job that does it.
- how matters only for memory and processors. "exact": they give the new number. "add" or "remove": they give a number to add or take away. \
"more" or "less": they want it changed and give no number. "open": they do not ask for a change."""


def number(text, kind):
    """The one amount that a sentence gives, in MiB or threads. None when there is none, or more than one."""
    if re.search(r"\bhalf\b", text, re.I):
        return None
    unit = r"gigabytes?|gigs?|gi?b?|mi?b?" if kind == "memory" else r"(?:v?cpus?|processors?|cores?|threads?)"
    text = re.sub(r"\b(" + "|".join(WORDS) + r")\b(?=\s*(" + unit + r")\b)", lambda m: str(WORDS[m[1].lower()]), text, flags=re.I)
    found = re.findall(r"(?<![\w.])(\d+(?:[.,]\d+)?)\s*(" + unit + r")?(?![\w%])", text, re.I)
    found = [(float(n.replace(",", ".")), u.lower()) for n, u in found]
    found = [x for x in found if x[1]] or found         # "Windows 11 with 24 GB" means 24
    if kind == "memory":
        found = [int(n * (1 if not u and n >= 512 else UNITS[u])) for n, u in found]    # nobody means 4096 GiB
    return int(found[0][0] if kind != "memory" else found[0]) if len(set(found)) == 1 and (found[0] if kind == "memory" else found[0][0]) >= 1 else None


# Words that make a number something to add or to take away. Without one of them it is the new size.
STEP = re.compile(r"\b(add(ed|ing|s)?|more|extra|additional(ly)?|another|further|plus|by|on top|increase|raise|less|fewer|minus|remove|take|away|reduce|lower|cut|drop)\b", re.I)


def how_said(text, how):
    """The AI's word for how a number is meant, checked against the sentence itself. The small model once took "give it 2 GB of memory" for two more, and
    only words such as "more" or "add" say that."""
    return "exact" if how in ("add", "remove") and not STEP.search(text) else how


def target(kind, how, amount, now, rows, most):
    """(the new size or None, why not). rows: the sizes that possible.choices() offers. most: what this computer has."""
    if how in ("exact", "add", "remove"):
        if amount is None:
            return None, "I could not read one clear number in that, so choose it here."
        new = amount if how == "exact" else now + amount if how == "add" else now - amount
    else:
        sizes = sorted(r[0] for r in rows)
        if how == "more":                       # about twice as much, or else the next size that there is
            fits = [s for s in sizes if s >= now * 2] or [s for s in reversed(sizes) if s > now]
        else:
            fits = [s for s in reversed(sizes) if s <= now / 2] or [s for s in sizes if s < now]
        if not fits:
            return None, f"There is no {'larger' if how == 'more' else 'smaller'} size that suits this VM and this computer."
        new = fits[0]
    if new == now:
        return None, "The VM has that already."
    if new < (64 if kind == "memory" else 1):
        return None, "That is too little for a VM."
    if new > most:
        return None, "That is more than this computer can give."
    return new, ""


def by_hand(root, kind):
    """Why a VM's own settings need the page and not a single number, or ''."""
    if root.find("cpu/numa") is not None or root.find("numatune") is not None:
        return "This VM divides its memory and processors into groups (NUMA), so change it here or in its XML."
    if kind == "memory" and root.find("maxMemory") is not None:
        return "This VM has a special limit for memory (maxMemory), so change it here or in its XML."
    if kind == "processors" and (root.find("cpu/topology") is not None or root.find("vcpus") is not None or root.find("cputune/vcpupin") is not None):
        return "This VM's sockets, cores and threads were set by hand, so change them here together."
    return ""


def size_now(root, kind):
    """What the VM has now, in MiB or threads. "current" is what it uses, which can be less than what it may grow to."""
    if kind == "memory":
        return mib(root, "currentMemory")
    v = root.find("vcpu")
    return int(v.get("current") or v.text)


def resize(root, kind, new):
    """Give the VM this many MiB or threads. What it can grow to stays, when it is set apart and still large enough."""
    if kind == "memory":
        most, now = mib(root), mib(root, "currentMemory")
        for tag, value in (("memory", new if most == now else max(most, new)), ("currentMemory", new)):
            put_mib(root, tag, value)
        return
    v = root.find("vcpu")
    most = new if not v.get("current") else max(int(v.text), new)
    v.text = str(most)
    v.attrib.pop("current", None)
    if most != new:
        v.set("current", str(new))


def shown(kind, n):
    """A size in the words that the person reads."""
    return f"{n / 1024:g} GiB of memory" if kind == "memory" else f"{n} processor thread" + ("" if n == 1 else "s")


def named(text, vms):
    """The VM that a sentence names, or None. vms: [(name, anything)]. Not when a new VM is asked for."""
    if NEW.search(text):
        return None
    found = [(n, x) for n, x in vms if re.search(r"(?<![\w.-])" + re.escape(n) + r"(?![\w-]|\.\w)", text, re.I)]
    names = [n for n, _x in found]
    found = [x for n, x in found if not any(n != m and n.lower() in m.lower() for m in names)]     # "Proxmox 9" also contains a VM called "Proxmox"
    return found[0] if len(found) == 1 else None
