"""The shared ways to read and write the program's files, and the places that hand them their own differences."""
import io
import json
import os
import stat
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from virtmenu import own_files  # noqa: E402


def rights(path):
    return stat.S_IMODE(os.stat(path).st_mode)


def test_a_file_that_cannot_be_used_counts_as_what_the_caller_says(tmp_path):
    f = tmp_path / "a.json"
    assert own_files.read_json(f, {}) == {} and own_files.read_json(f, []) == []
    f.write_text('{"half": ')
    assert own_files.read_json(f, {}) == {}
    f.write_bytes(b"\xff\xfe\x00")
    assert own_files.read_json(f, {}) == {}
    f.write_text("[1, 2]")
    assert own_files.read_json(f, {}) == {} and own_files.read_json(f, []) == [1, 2]


def test_a_failed_write_leaves_the_old_file(tmp_path):
    f = str(tmp_path / "in" / "a.json")
    own_files.write_json(f, {"a": 1})
    with pytest.raises(TypeError):
        own_files.write_json(f, {"a": object()})
    assert json.load(open(f)) == {"a": 1} and os.listdir(tmp_path / "in") == ["a.json"]


def test_a_private_file_is_private_also_over_what_a_crash_left(tmp_path):
    f = str(tmp_path / "in" / "a.json")
    old = os.umask(0o022)
    try:
        own_files.write_json(f, 1, mode=0o600, folder_mode=0o700, aside=".tmp")
        assert rights(f) == 0o600 and rights(tmp_path / "in") == 0o700
        with open(f + ".tmp", "w") as left:
            left.write("something much longer than the new contents")
        os.chmod(f + ".tmp", 0o644)
        own_files.write_json(f, 2, mode=0o600, aside=".tmp")
        assert rights(f) == 0o600 and open(f).read() == "2"
        own_files.write_text(f, "x")
        assert rights(f) == 0o644, "without a mode it gets the usual rights"
    finally:
        os.umask(old)


def test_letters_stay_readable_only_where_that_is_wanted(tmp_path):
    f = str(tmp_path / "a.json")
    own_files.write_json(f, "é")
    assert open(f).read() == '"\\u00e9"'
    own_files.write_json(f, "é", plain=False)
    assert open(f, encoding="utf-8").read() == '"é"'


def test_a_download_can_be_stopped_and_is_measured():
    class Stop(Exception):
        pass
    data, out, seen = b"x" * (2 << 20) + b"y", io.BytesIO(), []
    sha = own_files.download(io.BytesIO(data), out, lambda: False, lambda done, total: seen.append((done, total)), len(data), Stop)
    import hashlib
    assert sha == hashlib.sha256(data).hexdigest() and out.getvalue() == data
    assert seen == [(1 << 20, len(data)), (2 << 20, len(data)), (len(data), len(data))]
    with pytest.raises(Stop, match="Stopped."):
        own_files.download(io.BytesIO(data), io.BytesIO(), lambda: True, lambda *_: None, 0, Stop)
