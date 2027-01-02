"""What every new VM gets besides the questions on the page Create: how QEMU writes to its disk, its card for the network, and some small devices.

Nearly nobody needs any of this, so the page Create does not ask for it. It is under Settings, New VMs, and tuning.py puts the person's choices into the
names below. An empty one means "as usual": then virt-install decides, exactly as it did before these choices existed.

No GTK here, and nothing that asks libvirt. The functions only turn the choices into virt-install's options."""

# -- the disk that a new VM starts from
CACHE = ""              # how QEMU keeps what the VM writes: none, writeback, writethrough, directsync or unsafe
IO = ""                 # which of Linux' ways QEMU uses for reading and writing: native, threads or io_uring
DISCARD = ""            # what happens when the VM deletes something: unmap gives the room back, ignore keeps it
ZEROES = ""             # what happens when the VM writes nothing but zeroes: off, on (written as an empty place) or unmap

# -- its card for the network
NIC = ""                # the model, such as virtio or e1000e
QUEUES = 0              # over how many processors the network's work is spread. 0: as usual, which is one

# -- small devices, and what the VM does as a whole
BALLOON = ""            # "none": no memory balloon, with which this computer can ask for memory back
RNG = ""                # "none": no source of random numbers from this computer
WATCHDOG = ""           # what a watchdog does when the VM's system hangs: reset, poweroff, pause, or none for doing nothing
CRASH = ""              # what happens after a crash that the VM's system reports: restart, preserve or destroy
CLOCK = ""              # what the VM's clock shows at the start: utc or localtime
SHARES = True           # whether Linux may keep equal pages of memory of several VMs only once
BOOT_MENU = 0           # for how many seconds the BIOS offers its menu at each start. 0: not at all


def disk():
    """The options for the main disk, to be merged with those for how it is connected. Empty ones are left out by core.opts()."""
    return {"cache": CACHE, "io": IO, "discard": DISCARD, "driver.detect_zeroes": ZEROES}


def network(model, network_kind):
    """The options for the network card. model: what the machine itself asks for, "" for no wish. That one counts, because an old system has no driver for others."""
    mine = model or NIC
    # Only a VirtIO card has several queues. virt-install takes VirtIO by itself for most systems, but nobody can say so here, so the model must be chosen
    many = QUEUES if QUEUES > 1 and mine == "virtio" and network_kind not in ("none", "user") else ""
    return {"model": mine, "driver.queues": many}


def machine(kind, clock_is_set):
    """The options for the rest. kind: "current", "older" or "dos", the kind of computer that the VM is. clock_is_set: a machine from VirtualBox has said what its clock shows."""
    out = []
    if kind != "dos":                           # DOS has no driver for any of these, and some of its programs stumble over devices that they don't know
        if BALLOON:
            out += ["--memballoon", BALLOON]
        if RNG:
            out += ["--rng", RNG]
        if WATCHDOG:
            out += ["--watchdog", f"model=i6300esb,action={WATCHDOG}"]
    if CRASH:
        out += ["--events", f"on_crash={CRASH}"]
    if CLOCK and not clock_is_set:
        out += ["--clock", f"offset={CLOCK}"]
    if not SHARES:
        out += ["--memorybacking", "nosharepages=yes"]
    if BOOT_MENU:
        out += ["--boot", f"bootmenu.enable=yes,bootmenu.timeout={BOOT_MENU * 1000}"]
    return out
