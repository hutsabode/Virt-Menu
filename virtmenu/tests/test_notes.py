"""The notes in a VM's definition. libvirt keeps only one element for each namespace, so no two notes may share one."""
import xml.etree.ElementTree as ET

from virtmenu import nested, notes, virtual_screen

VM = """<domain><name>w</name><os><type arch="x86_64" machine="pc-q35-10.0">hvm</type></os><features><acpi/></features><cpu mode="custom"><model>EPYC</model></cpu>
<devices><graphics type="spice"/><graphics type="vnc"/><video><model type="qxl"/></video></devices></domain>"""


def through_libvirt(root):
    """What libvirt keeps of a definition: of each namespace below <metadata> only the first element."""
    root, seen = ET.fromstring(ET.tostring(root, encoding="unicode")), set()
    meta = root.find("metadata")
    for el in list(meta) if meta is not None else ():
        space = el.tag.partition("}")[0]
        if space in seen:
            meta.remove(el)
        seen.add(space)
    return root


def shape(root):
    return ET.canonicalize(ET.tostring(root, encoding="unicode"), strip_text=True)


def test_all_notes_stay_side_by_side():
    root = ET.fromstring(VM)
    for name in (notes.SCREEN, notes.INSIDE, notes.HYPERV):
        notes.write(root, name, name)
        root = through_libvirt(root)
    assert [notes.read(root, n) for n in (notes.SCREEN, notes.INSIDE, notes.HYPERV)] == ["screen", "inside", "hyperv"]
    for name in (notes.SCREEN, notes.INSIDE, notes.HYPERV):
        notes.write(root, name, None)
    assert root.find("metadata") is None


def test_a_note_of_an_older_version_is_read_and_moved():
    root = ET.fromstring(VM.replace("<name>", '<metadata><v:inside xmlns:v="https://virtmenu.invalid/screen">old</v:inside></metadata><name>'))
    assert notes.read(root, notes.INSIDE) == "old" and notes.read(root, notes.SCREEN) is None
    notes.write(root, notes.SCREEN, "new")
    root = through_libvirt(root)
    assert notes.read(root, notes.INSIDE) == "old" and notes.read(root, notes.SCREEN) == "new"


def test_three_changes_can_be_taken_back_in_any_order():
    steps = {"screen": (lambda r: virtual_screen.change(r, virtual_screen.OFF), lambda r: virtual_screen.change(r, virtual_screen.ON)),
             "iommu": (lambda r: nested.change(r, [], True, True), lambda r: nested.change(r, [], False)), "hyperv": (nested.hyperv_on, nested.hyperv_off)}
    for back in (("screen", "iommu", "hyperv"), ("hyperv", "iommu", "screen"), ("iommu", "hyperv", "screen")):
        root = ET.fromstring(VM)
        for name in ("screen", "iommu", "hyperv"):
            root = through_libvirt(steps[name][0](root))
        for name in back:
            root = through_libvirt(steps[name][1](root))
        assert shape(root) == shape(ET.fromstring(VM)), back
