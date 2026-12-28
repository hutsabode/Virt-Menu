import json
import os

import pytest

pytest.importorskip("gi")
pytest.importorskip("libvirt")
from virtmenu import later, possible  # noqa: E402


def one(uuid="u-1", **k):
    return dict(version=1, uuid=uuid, which="ai", uri="qemu:///system", name="w", given={}, xml={}, forms={}, customize=False, when=1.0, now="finish", **k)


def test_kept_and_read_again(tmp_path, monkeypatch):
    monkeypatch.setattr(later, "FOLDER", str(tmp_path / "drafts"))
    assert later.load() == {}
    later.keep(one())
    assert os.stat(later.path_of("u-1")).st_mode & 0o777 == 0o600
    assert later.load()["u-1"]["name"] == "w"
    (tmp_path / "drafts" / "bad.json").write_text("{")
    (tmp_path / "drafts" / "old.json").write_text(json.dumps(dict(version=0)))
    assert list(later.load()) == ["u-1"]                    # one damaged file does not hide the others
    later.drop("u-1")
    later.drop("u-1")
    assert later.load() == {}


def test_what_is_recommended_fits_next_to_running_vms():
    s = dict(system="windows11", title="", cards=["x"], size=100, memory=0, vcpus=0)
    f = dict(memory=64, threads=24, disk=900)
    best = lambda f: {k: next(r[0] for r in rows if r[3]) for k, _t, rows, _u in possible.choices(s, f)}
    assert best(f)["memory"] == 32 * 1024 and best(f)["vcpus"] == 12
    now = best(dict(f, free=14, taken=16))
    assert now["memory"] == 12 * 1024 and now["vcpus"] == 8
    assert best(dict(f, free=0, taken=99))["memory"] >= 4 * 1024      # never less than the system needs
