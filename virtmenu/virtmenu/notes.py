"""Notes that virtual-virtman keeps in a VM's own definition, below <metadata>: what a VM had before a change, so that the change can be taken back. They are
there and not in virtual-virtman's settings, so that they go along when the VM is cloned or moved.

Every note needs an XML namespace of its own. libvirt keeps only one element for each namespace and silently drops the others. Up to 1.69.0, the notes of
the virtual screen and of the virtual IOMMU shared one, so the second of them was lost, and with it the way back."""
import xml.etree.ElementTree as ET

BASE = "https://virtmenu.invalid/"
SHARED = BASE + "screen"                                    # the namespace that all notes had up to 1.69.0. The virtual screen's note stays in it
SCREEN, INSIDE, HYPERV = "screen", "inside", "hyperv"       # virtual_screen.py, and the two choices in nested.py
CORES = "cores"                                             # cores.py: what the VM had before it got cores of its own
for _name, _prefix in ((SCREEN, "virtmenu"), (INSIDE, "virtmenu-inside"), (HYPERV, "virtmenu-hyperv"), (CORES, "virtmenu-cores")):
    ET.register_namespace(_prefix, BASE + _name)            # else ElementTree would call them ns0, ns1 and so on


def _tag(name):
    return f"{{{BASE}{name}}}{name}"


def read(root, name):
    """The text of a note, or None when there is none. A note that an older version wrote counts, too."""
    for tag in (_tag(name), f"{{{SHARED}}}{name}"):
        el = root.find(f"metadata/{tag}")
        if el is not None:
            return el.text or ""
    return None


def write(root, name, text):
    """Write a note in place of the earlier one. None takes it out, and <metadata> with it when nothing else is in there."""
    meta = root.find("metadata")
    if meta is None:
        if text is None:
            return
        meta = ET.Element("metadata")
        root.insert(0, meta)
    for el in list(meta):
        if el.tag.startswith(f"{{{SHARED}}}"):              # from an older version: into its own namespace, or it and a new note could not both stay
            el.tag = _tag(el.tag.partition("}")[2])
        if el.tag == _tag(name):
            meta.remove(el)
    if text is not None:
        ET.SubElement(meta, _tag(name)).text = text
    elif not len(meta):
        root.remove(meta)
