"""Reading and writing one value of a device's XML by its path.

Paths: a/@b is an attribute, a/# a text, and a/? whether the element is there."""
import xml.etree.ElementTree as ET


def _split(path):
    head, _, last = path.rpartition("/")
    return head, last


def get(el, path):
    """The value at a path, see above. What is missing in the XML gives "", or False for a/?, because for libvirt it means the default."""
    head, last = _split(path)
    node = el.find(head) if head else el
    if last == "?":
        return node is not None
    if node is None:
        return ""
    return (node.text or "") if last == "#" else node.get(last[1:], "")


def put(el, path, value):
    """Write a value to a path, see above. Elements on the way are made when they are needed. An empty value takes the entry out, and with it the
    elements that are empty then, so that switching something on and off again leaves the XML as it was."""
    head, last = _split(path)
    node, chain = el, []
    for tag in filter(None, head.split("/")):
        kid = node.find(tag)
        if kid is None:
            if value in ("", False):
                return
            kid = ET.SubElement(node, tag)
        chain.append((node, kid))
        node = kid
    if last == "?":
        if not value:
            chain[-1][0].remove(node)
        return
    if last == "#":
        node.text = value or None
    elif value == "":
        node.attrib.pop(last[1:], None)
    else:
        node.set(last[1:], value)
    for parent, kid in reversed(chain):          # leave no empty shells behind
        if not kid.attrib and not len(kid) and not kid.text:
            parent.remove(kid)
