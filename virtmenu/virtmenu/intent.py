"""Compares what this computer's settings want for the graphics cards with what is really in effect.

People name cards for VMs in many places: kernel options, modprobe.d, driverctl, lists of modules, hooks. Some of
these are not read any more, or come too late. The way out is always the same: give the card to a VM in virtual-virtman.
"""
import glob
import os
import re

from . import distro, gpu
from .distro import HOST
from .gpu import P, read

MODULES = "/etc/initramfs-tools/modules"
HOOKS = "/etc/libvirt/hooks"
OURS = {gpu.UDEV_RULE, gpu.DRACUT_CONF, gpu.INITRAMFS_HOOK}


def lines(path):
    """The lines of a settings file that count."""
    return [x.strip() for x in read(path).splitlines() if x.strip() and not x.strip().startswith("#")]


def real(path):
    """A path that was found under gpu.ROOT, without it."""
    return path[len(gpu.ROOT):] if gpu.ROOT else path


def files(pattern):
    return [real(f) for f in sorted(glob.glob(P(pattern), recursive=True)) if os.path.isfile(f)]


def uses_dracut():
    return os.path.exists(P("/usr/bin/dracut"))


def dead_lines():
    """Lines about vfio in a list that belongs to initramfs-tools, when the startup image is made by dracut."""
    return [x for x in lines(MODULES) if re.search(r"vfio|softdep", x)] if uses_dracut() else []


def ids_wanted():
    """{"vendor:device": where} for the models that are set aside for VMs."""
    out = {}
    places = [("the kernel options", read("/proc/cmdline") + " " + gpu.kernel_options(read(gpu.GRUB_CFG)), r"\bvfio[-_]pci\.ids=(\S+)")]
    places += [(f, "\n".join(lines(f)), r"options\s+vfio[-_]pci\s.*?\bids=(\S+)") for f in files("/etc/modprobe.d/*.conf")]
    for where, text, pattern in places:
        for value in re.findall(pattern, text):
            for x in value.strip("\"'").split(","):
                out.setdefault(":".join(x.split(":")[:2]).lower(), where)
    return out


def wanted(devs):
    """{address: [where it says that this device is for VMs]}, leaving out virtual-virtman's own setup."""
    out, ids = {}, ids_wanted()
    for a, d in devs.items():
        if f"{d.vendor}:{d.device}" in ids:
            out.setdefault(a, []).append(ids[f"{d.vendor}:{d.device}"])
    for a, (path, driver) in gpu.driverctl_saved().items():
        if a in devs and driver == "vfio-pci":
            out.setdefault(a, []).append(path)
    return out


def early_files(driver):
    """Settings that make vfio-pci come before this driver, or that put it into the startup image."""
    name = driver.replace("-", "_")
    out = [f for f in files("/etc/modprobe.d/*.conf")
           if any(re.match(rf"softdep\s+{re.escape(name)}\s+pre:.*\bvfio[-_]pci\b", x.replace(driver, name)) for x in lines(f))]
    return out + [f for f in files("/etc/dracut.conf.d/*.conf") if f not in OURS and any("vfio" in x for x in lines(f))]


def newer(paths, when):
    """Those of the files that were changed after this time. when: usually the last start of the computer. A change after that has no effect yet."""
    out = []
    for p in paths:
        try:
            if os.stat(P(p)).st_mtime > when:
                out.append(p)
        except OSError:
            pass
    return out


def last_start():
    m = re.search(r"^btime (\d+)", read("/proc/stat"), re.M)
    return int(m[1]) if m else 0


def images():
    """{kernel: when its startup image was made, or None if it has none} for every kernel that can be started."""
    out = {}
    for kernel in distro.kernels():
        try:
            out[kernel] = os.stat(P(distro.image_of(kernel))).st_mtime
        except OSError:
            out[kernel] = None
    return out


def behind(paths):
    """The kernels whose startup image is older than one of these settings, or missing."""
    times = [os.stat(P(p)).st_mtime for p in paths if os.path.exists(P(p))]
    return [k for k, t in images().items() if times and (t is None or t < max(times))]


def hooks():
    """The person's own libvirt hooks that hand hardware over: [(path, its text)]."""
    out = []
    for f in dict.fromkeys(files(HOOKS + "/qemu") + files(HOOKS + "/qemu.d/**/*")):
        text = read(f)
        if f != gpu.LIBVIRT_HOOK and re.search(r"nodedev-detach|driver_override|vfio|vtconsole|modprobe\s+-r|/unbind", text):
            out.append((f, "\n".join(x for x in text.splitlines() if not x.strip().startswith("#"))))
    return out


def hooks_for(vm, devs, addrs):
    """The person's own hooks that would hand over the same hardware for this VM: {path: "move" or "mention"}. A script in the VM's own folder can be
    set aside. One script for all VMs may do more than that, so it is only mentioned."""
    out = {}
    for path, text in hooks():
        own = path.startswith(f"{HOOKS}/qemu.d/{vm}/")
        named = re.search(rf"(?<![\w-]){re.escape(vm)}(?![\w-])", text)
        always = not re.search(r"(?m)^\s*(if|case)\b|\[\[?\s", text)   # it does the same for every VM
        there = any(a.replace(":", "_").replace(".", "_") in text or a in text for a in addrs)
        # scripts of other VMs in qemu.d/<their name>/ do not run for this one
        if own or path.count("/") <= 5 and (named or there and always):
            out[path] = "move" if own else "mention"
    return out


def hook_notes(devs):
    """What is worth knowing about those hooks: [(level, text, the full story)]."""
    out = []
    for path, text in hooks():
        found = {f"{a}:{b}:{c}.{d}" for a, b, c, d in re.findall(r"([0-9a-f]{4})[_:]([0-9a-f]{2})[_:]([0-9a-f]{2})[_.]([0-7])", text)}
        mine = [devs[a] for a in sorted(found) if a in devs]
        said = f"Your own hook {path} hands over {', '.join(d.name for d in mine) or 'hardware'} when a VM starts. virtual-virtman leaves it alone."
        for driver in re.findall(r"modprobe\s+(?:-\w+\s+)*-r\s+([\w-]+)", text):
            others = [d for d in devs.values() if d.driver == driver and d.addr not in found and d.is_gpu]
            if others:
                said += (f" It tries to unload {driver}, which cannot work while {others[0].name} runs {HOST}'s screen with it."
                         " Stopping gdm3 is what lets it through.")
                break
        if re.search(r"^\s*(sudo\s+)?virsh\b", text, re.M):
            said += " It calls virsh, and libvirt warns that this can freeze it when done inside a hook."
        if mine and all(d.driver == "vfio-pci" for d in mine):
            said += " The hardware is free for VMs already, so the VM starts without this hook as well."
        from . import explain
        out.append(("note", said, explain.story(path)))
    return out


def stuck(devs):
    """Graphics cards that are meant for VMs, but of which Ubuntu's driver has a part. Cards that a setup of ours covers are not here, because
    gpu.held() looks after those. [(card, its parts that Ubuntu has, why, the state)], state: "wait", "image" or "wrong"."""
    want, ours, out = wanted(devs), set(), []
    for p in [*gpu.load_plans().values(), gpu.load_reserved()]:
        ours |= set(p.get("devices", []))
    for card in gpu.gpus(devs):
        parts = [d for d in devs.values() if d.slot == card.slot and d.vendor == card.vendor]
        if ours & {d.addr for d in parts} or not any(d.addr in want for d in parts):
            continue
        taken = [d for d in parts if d.driver not in ("", "vfio-pci")]
        # only the sound part is named: perhaps on purpose, so only the picture part counts
        if card not in taken or card.addr not in want:
            continue
        early = early_files(card.driver)
        fresh = newer(early, last_start())
        state = "wrong" if not fresh else "image" if behind(fresh) else "wait"
        why = []
        dead = dead_lines()
        if dead:
            why.append(f"{MODULES} has lines for this ({'; '.join(dead)}). This Ubuntu makes its startup image with dracut, which does not read that file.")
        if card.addr in gpu.driverctl_saved() and not gpu.driverctl_works():
            why.append(f"Your driverctl setting is saved in {gpu.DRIVERCTL}, but {HOST} is not reading it: its package puts driverctl's startup rule into the wrong folder.")
        if f"{card.vendor}:{card.device}" in ids_wanted():
            why.append(f"The kernel options name it, but they only count once vfio-pci runs, and {card.driver} starts before that.")
        out.append((card, taken, why, state, fresh))
    return out


def looked_after(devs):
    """The addresses that a setup of ours, or a hint in the settings, covers already."""
    return {a for p in [*gpu.load_plans().values(), gpu.load_reserved()] for a in p.get("devices", [])} | {card.addr for card, *_ in stuck(devs)}


def not_set_up(devs, vm, addrs):
    """Graphics cards that a VM names in its definition, while Ubuntu's driver has them and no setup hands them over."""
    busy, own = looked_after(devs), hooks_for(vm, devs, addrs)
    return [] if own else [devs[a] for a in addrs if a in devs and devs[a].is_gpu and a not in busy and devs[a].driver not in ("", "vfio-pci")]


def spare(devs):
    """Graphics cards that Ubuntu's desktop does not need, and that no setting mentions. Laptops use both of theirs."""
    host = gpu.pick_host_gpu(devs)
    if gpu.is_laptop() or gpu.snap_kernel() or not host or not host.displays:
        return host, []
    busy, own = looked_after(devs), gpu.desktop_cards(devs)
    return own[0] if own else host, [d for d in gpu.gpus(devs) if d.slot != host.slot and d not in own and d.addr not in busy and d.driver not in ("", "vfio-pci")]


def notes(devs=None):
    """What does not fit together, for the advice: [(level, text, the page that helps or None, the full story)]."""
    devs = gpu.scan() if devs is None else devs
    out = []
    for card, taken, why, state, fresh in stuck(devs):
        more = "\n".join([f"{d.name} ({d.addr}) has the driver {d.driver}." for d in taken] + ["•  " + w for w in why] +
                         [f"At startup the first driver that fits a card gets it. When a VM has the card in virtual-virtman, {HOST} leaves it alone from the start, and "
                          "any VM can take it when it starts."])
        if state == "wait":
            out.append(("warn", f"{card.name} is still with {HOST}'s driver {card.driver}. {' and '.join(fresh)} changed after the last start, "
                                "so restart this computer. Then look here again.", None, more))
        elif state == "image":
            out.append(("warn", f"{card.name} is meant for VMs, but {' and '.join(fresh)} changed after the startup image for {', '.join(behind(fresh))} was made, so a restart is not enough.", "images", more + "\n" + KERNELS))
        else:
            out.append(("warn", f"{card.name} is meant for VMs, but {HOST}'s driver {card.driver} takes it at every start. Give it to a VM in virtual-virtman, which fixes that for all VMs.", "gpu-home", more))
    old = other_kernels(devs)
    if old and not any(where == "images" for _l, _t, where, _m in out):
        out.append(("warn", f"The startup image for {', '.join(old)} does not have your settings for VMs yet. If you start that kernel, {HOST} can take the card.",
                    "images", KERNELS))
    return out + [(level, text, None, more) for level, text, more in hook_notes(devs)]


KERNELS = "Every kernel has its own startup image in /boot, and each image has its own copy of the settings for drivers. The kernel options are the same for all of them." if distro.family() != "debian" else ("Every kernel has its own startup image in /boot, and each image has its own copy of the settings for drivers. The kernel options from GRUB are the same for all of them.\n"
           "update-initramfs -u -k all makes the images again for all kernels that have one. A kernel that is installed later gets an image with the settings by itself.\n"
           "On Ubuntu 26.04 the low-latency kernel is the normal kernel with other options from GRUB, so it uses the same image.")


def other_kernels(devs):
    """Kernels that would start without the newest settings for VMs."""
    ours = [gpu.UDEV_RULE, gpu.DRACUT_CONF, gpu.INITRAMFS_HOOK] if gpu.read(gpu.UDEV_RULE) else []
    used = {d.driver for d in gpu.gpus(devs)} | {"amdgpu", "nouveau", "nvidia", "i915", "xe"}
    own = [f for driver in used for f in early_files(driver)]
    return behind([*ours, *dict.fromkeys(own)])


def refresh():
    """Make the startup images of all kernels again."""
    for kernel, when in images().items():
        gpu.log(f"Making the startup image for {kernel}. This can take a minute or two.")
        code, out = gpu.run(*distro.image_command(kernel, when is None), timeout=1200)
        if code:
            raise gpu.GpuError(f"The startup image for {kernel} could not be made:\n{out[-1500:]}")
    gpu.log("Done.")


# ---------------------------------------------------------------- cards kept by older versions

def release():
    """Give back the cards that an older version kept for VMs in general, and put back the settings that it tidied, if nobody changed them since."""
    old = gpu.load_reserved()
    if not old:
        raise gpu.GpuError("No cards are kept for VMs in general.")
    devs, plans = gpu.scan(), gpu.load_plans()
    files_ = {p: f for p, f in gpu.system_files(plans, devs, {}).items() if gpu.current_text(p) is not None and not p.startswith(gpu.DRIVERCTL)}
    for path, t in old.get("tidied", {}).items():
        if (path == MODULES or path.startswith(gpu.DRIVERCTL + "/pci-")) and gpu.current_text(path) == t["now"]:
            files_[path] = (t["was"], 0o644)
    files_[gpu.RESERVED] = (None, 0o644)
    reboot = gpu._commit(plans, devs, files_)
    gpu.log(f"The hardware goes back to {HOST} at the next restart." if reboot else "Done.")
    return reboot
