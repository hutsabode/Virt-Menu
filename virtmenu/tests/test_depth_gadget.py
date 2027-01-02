"""The front/back button that comes along: our copy, the separate package, and a folder of the person's own never get in each other's way."""
import json

import pytest

from virtmenu import depth_gadget as dg


def extension(folder, version):
    (folder / "schemas").mkdir(parents=True)
    (folder / "metadata.json").write_text(json.dumps({"uuid": dg.NAME, "version-name": version}))
    return folder


@pytest.fixture
def places(tmp_path, monkeypatch):
    ours, own = extension(tmp_path / "ours", "1.0.1"), tmp_path / "home" / "extensions" / dg.NAME
    monkeypatch.setattr(dg, "OURS", str(ours))
    monkeypatch.setattr(dg, "PACKAGE", str(tmp_path / "package"))
    monkeypatch.setattr(dg, "home", lambda: str(own))
    return tmp_path, own


def test_our_copy_comes_once_and_is_renewed(places):
    tmp, own = places
    assert dg.bring() and dg.version(own) == "1.0.1" and (own / dg.MARK).exists() and not dg.bring()
    (tmp / "ours" / "metadata.json").write_text('{"version-name": "1.1"}')
    (own / "left over").touch()
    assert dg.bring() and dg.version(own) == "1.1" and not (own / "left over").exists()
    assert [p.name for p in own.parent.iterdir()] == [dg.NAME]


def test_the_separate_package_wins(places):
    tmp, own = places
    dg.bring()
    extension(tmp / "package", "1.2")
    assert dg.bring() and not own.exists() and not dg.bring()


def test_a_change_at_the_start_asks_for_a_new_sign_in(places, monkeypatch):
    monkeypatch.setattr(dg, "there", lambda: True)
    monkeypatch.setattr(dg, "is_on", lambda: True)
    monkeypatch.setattr(dg, "changed", False)
    dg.renew()
    assert dg.changed
    dg.renew()
    assert not dg.changed
    monkeypatch.setattr(dg.programs, "_call", lambda *_a: ({"path": "/gone with an update"},))
    assert dg.stale()                           # virtual-virtman was started again, and GNOME still runs the deleted copy
    monkeypatch.setattr(dg.programs, "_call", lambda *_a: ({"path": str(places[1])},))
    assert not dg.stale()


def test_a_folder_of_the_person_stays(places):
    tmp, own = places
    extension(own, "0.9")
    assert not dg.bring() and dg.version(own) == "0.9"
    extension(tmp / "package", "1.2")
    assert not dg.bring() and dg.version(own) == "0.9"


def test_the_files_that_come_along_are_complete():
    from pathlib import Path
    here = Path(__file__).parent.parent / "data" / "depth-gadget"
    assert json.loads((here / "metadata.json").read_text())["uuid"] == dg.NAME and {"LICENSE", "extension.js", "prefs.js", "schemas"} <= {p.name for p in here.iterdir()}


def test_both_parts_in_gnome_call_the_vms_windows_the_same():
    """AmigaGadget looks for the layers that our own part lays over a VM's windows. Under another name it would take the mouse away from the VM's own button again."""
    from pathlib import Path
    data = Path(__file__).parent.parent / "data"
    assert all("'virtual-virtman cover'" in (data / d / "extension.js").read_text() for d in ("gnome-extension", "depth-gadget"))
