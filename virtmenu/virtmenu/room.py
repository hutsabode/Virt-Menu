"""Whether a VM's memory fits into this computer now, and what to offer when it does not: less memory, for this start only."""
from . import assistant as ai
from .details import mib, system_of
from .distro import HOST

LEAST = 512                                     # MiB. Less than this is never offered


def fixed(root):
    """Whether the amount belongs to other settings, which would no longer fit: large pages, NUMA cells and memory modules."""
    return any(root.find(p) is not None for p in ("memoryBacking/hugepages", "cpu/numa", "maxMemory", "devices/memory"))


def look(h, uuid):
    """What shortage() says about a VM that is about to start. A saved VM goes on with the memory that it had."""
    d = h.dom(uuid)
    if not h.local or d.isActive() or d.hasManagedSaveImage(0):
        return None
    return shortage(h.xml(uuid), h.in_use())


def shortage(root, now):
    """None when the VM fits, or when nobody can say. Else dict(need, spare, fits, low, title, who), in MiB. fits: what it can have instead, 0 for nothing sensible.
    now: Host.in_use()"""
    need = mib(root)
    if now.get("spare") is None or need <= now["spare"] or root.find("memoryBacking/hugepages") is not None:
        return None
    key, title = system_of(root)
    low = ai.SYSTEMS[key][2] * 1024 if key in ai.SYSTEMS and key != "other" else 0
    step = 1024 if now["spare"] >= 4096 else 256
    fits = now["spare"] // step * step
    if fixed(root) or fits < max(LEAST, low / 2):
        fits = 0
    return dict(need=need, spare=now["spare"], fits=fits, low=low, title=title, who=now["vms"], held=now["memory"], card=root.find("devices/hostdev[@type='pci']") is not None)


def gib(n):
    return f"{n / 1024:.3g} GiB"


def words(name, s):
    """(question, explanation, the button for less or "", the button for all of it)"""
    who = f"{' and '.join(s['who'])} {'hold' if len(s['who']) > 1 else 'holds'} {gib(s['held'] * 1024)}, and {HOST} needs some itself." if s["who"] else f"Other programs and {HOST} itself use the rest."
    text = f"{name} is set to {gib(s['need'])}, but only {gib(s['spare'])} can go to it now. {who}\n\n"
    if s["fits"]:
        text += (f"It can start with {gib(s['fits'])} this time. Its setting stays {gib(s['need'])}, and it gets that again at the next start with enough free memory.")
        if s["fits"] < s["low"]:
            text += f"\n\n{s['title']} should have {gib(s['low'])} or more, so expect it to be slow."
    else:
        text += "What is free is too little for it. Shut down another VM or close programs first."
    text += "\n\nWith all of it, " + (f"it may not start, or {HOST} may become very slow and close programs, because a VM with a passed-through device takes its whole memory at once."
                                      if s["card"] else f"{HOST} may become very slow and close programs once the VM uses it.")
    return (f"There is not enough free memory for {name}", text, f"Start with {gib(s['fits'])}" if s["fits"] else "", f"Start with all {gib(s['need'])}")
