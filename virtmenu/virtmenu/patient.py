"""Keeps the window alive while libvirt is busy. A VM that is starting, or a disk that doesn't answer, can hold libvirt up for minutes.

On the window's thread every question to libvirt goes through here and gets a short time. Work off that thread is not affected.
"""
import threading
from concurrent.futures import ThreadPoolExecutor, TimeoutError as TooLong

import libvirt

LIMIT = 1.5
# Questions that change nothing, so nobody minds if the answer comes too late. Everything else is waited for.
READS = {"XMLDesc", "state", "info", "isActive", "isPersistent", "isUpdated", "isAlive", "autostart", "blockInfo", "memoryStats", "metadata", "hasManagedSaveImage",
         "getCapabilities", "getDomainCapabilities", "getInfo", "getHostname", "getVersion", "getLibVersion", "getMemoryStats", "DHCPLeases",
         "lookupByUUIDString", "lookupByName", "lookupByID", "networkLookupByName", "storagePoolLookupByName", "storageVolLookupByPath", "storageVolLookupByName",
         "storagePoolLookupByVolume", "listAllDomains", "listAllNetworks", "listAllStoragePools", "listAllVolumes", "listAllSnapshots", "snapshotNum", "snapshotLookupByName",
         "snapshotCurrent", "hasCurrentSnapshot", "listVolumes", "listNetworks", "listAllDevices", "nodeDeviceLookupByName", "getXMLDesc", "getName", "isCurrent", "path"}
LOCAL = {"name", "UUIDString", "UUID", "ID", "getURI", "connect"}
workers = ThreadPoolExecutor(12, thread_name_prefix="libvirt")
KINDS = tuple(getattr(libvirt, n) for n in ("virConnect", "virDomain", "virNetwork", "virStoragePool", "virStorageVol", "virDomainSnapshot", "virNodeDevice",
                                          "virStream", "virSecret") if hasattr(libvirt, n))


class Busy(Exception):
    """libvirt did not answer in time. later is the answer that is still to come."""

    def __init__(self, later):
        super().__init__("libvirt is busy, for example because a VM is starting or a disk does not answer. Try again in a moment.")
        self.later = later


def keep_on(fn):
    """For what a timer repeats: GTK drops a timer whose function fails, so a busy moment would end it for good. This tries again at the next turn."""
    def turn(*args):
        try:
            return fn(*args)
        except Busy:
            return True
    return turn


def plain(x):
    return object.__getattribute__(x, "real") if type(x) is Patient else x


def wrap(x):
    if isinstance(x, KINDS):
        return Patient(x)
    return [wrap(i) for i in x] if isinstance(x, list) else x


class Patient:
    """A libvirt object whose answers are not waited for longer than LIMIT."""

    def __init__(self, real):
        self.real = real

    def __getattr__(self, name):
        """Hand on whatever is asked of the real object. A question on the window's thread is put to another thread and given a short time. What it
        returns is wrapped as well, so that the next question on that is also a patient one."""
        found = getattr(self.real, name)
        if not callable(found) or name in LOCAL:
            return found

        def ask(*args, **options):
            args = [plain(a) for a in args]
            if name not in READS or threading.current_thread() is not threading.main_thread():
                return wrap(found(*args, **options))
            later = workers.submit(found, *args, **options)
            try:
                return wrap(later.result(LIMIT))
            except TooLong:
                raise Busy(later) from None
        return ask


def for_window(conn):
    """conn itself, or on the window's thread one that never blocks it."""
    return Patient(conn) if threading.current_thread() is threading.main_thread() and for_window.on else conn


for_window.on = False                           # the window turns it on. virtmenu-gpu has none
